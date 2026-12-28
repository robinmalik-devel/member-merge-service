"""Builds golden records from every stored version. No database here, so it is easy to test.

The result depends only on WHICH versions exist, not the order they arrived in.
"""
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timezone

from app import matching, normalize
from app.normalize import Member

NAMESPACE = uuid.UUID("6f1c1b0e-3c39-4f0e-9a51-485900000001")
NEVER = datetime.min.replace(tzinfo=timezone.utc)
FIELDS = ("first_name", "last_name", "birth_year", "sex", "preferred_language", "phone", "care_manager", "risk_score")


@dataclass(frozen=True)
class Version:
    member: Member
    snapshot_date: date
    content_hash: str

    @property
    def event_time(self) -> datetime | None:
        """When this record was last true, or None if its date is missing or in the future."""
        return None if "contact_time_in_future" in self.member.flags else self.member.last_contact_at

    @property
    def order(self) -> tuple:
        """Sorts the winner first: newest event, then newest export, then lowest member_id."""
        event = self.event_time or NEVER
        return (-event.timestamp() if self.event_time else float("inf"), -self.snapshot_date.toordinal(),
                self.member.member_id, self.content_hash)


@dataclass(frozen=True)
class Golden:
    golden_id: uuid.UUID
    first_name: str
    last_name: str
    birth_year: int
    sex: str | None
    preferred_language: str | None
    phone: str | None
    care_manager: str | None
    risk_score: float | None
    open_gaps: list[str]
    last_contact_at: datetime | None
    last_contact_outcome: str | None
    opted_out: bool
    enrollment_status: str
    member_ids: list[str]
    flags: list[str]
    possible_duplicates: list[uuid.UUID]
    sources: dict


def golden_id(tenant_id: str, member_ids: list[str]) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{tenant_id}|{min(member_ids)}")


def survivor(tenant_id: str, versions: list[Version], possible: list[uuid.UUID]) -> Golden:
    """One person's best values. `versions` holds every version of all their source records."""
    ranked = sorted(versions, key=lambda v: v.order)
    values, sources = {}, {}

    def take(field: str, version: Version | None, value) -> None:
        values[field] = value
        if version:
            sources[field] = {"member_id": version.member.member_id, "snapshot_date": str(version.snapshot_date)}

    for field in FIELDS:  # the newest version that has a usable value
        winner = next((v for v in ranked if getattr(v.member, field) is not None), None)
        take(field, winner, getattr(winner.member, field) if winner else None)

    # An empty gap list is real news (every gap closed), so only an unusable list is skipped.
    gaps = next((v for v in ranked if "open_gaps_unusable" not in v.member.flags), None)
    take("open_gaps", gaps, list(gaps.member.open_gaps) if gaps else [])

    # The contact time and its outcome must come from the same record.
    contact = next((v for v in ranked if v.event_time), None)
    take("last_contact_at", contact, contact.event_time if contact else None)
    take("last_contact_outcome", contact, contact.member.last_contact_outcome if contact else None)

    # Safety rules that beat "newest wins": a merge must never make someone callable again.
    opt_out = next((v for v in ranked if v.member.opted_out), None)
    take("opted_out", opt_out or ranked[0], opt_out is not None)
    deceased = next((v for v in ranked if v.member.enrollment_status == "deceased"), None)
    status = deceased or next((v for v in ranked if v.member.enrollment_status != "unknown"), ranked[0])
    take("enrollment_status", status, status.member.enrollment_status)

    latest: dict[str, Version] = {}
    for version in ranked:
        latest.setdefault(version.member.member_id, version)
    flags = {flag for version in latest.values() for flag in version.member.flags}
    if values["phone"]:
        flags.discard("phone_unusable")
    explicit = [v.member.opted_out for v in versions if "opt_out_blank" not in v.member.flags]
    if explicit:
        flags.discard("opt_out_blank")
    if len(set(explicit)) > 1:
        flags.add("opt_out_conflict")
    if any(v.event_time and v.event_time.date() > v.snapshot_date for v in latest.values()):
        flags.add("contact_time_after_export")
    if possible:
        flags.add("possible_duplicate")

    member_ids = sorted(latest)
    return Golden(golden_id=golden_id(tenant_id, member_ids), member_ids=member_ids, flags=sorted(flags),
                  possible_duplicates=possible, sources=sources, **values)


def build(tenant_id: str, versions: Iterable[Version]) -> list[Golden]:
    by_member = defaultdict(list)
    for version in versions:
        by_member[version.member.member_id].append(version)

    # Match on each source record's current values, so an old phone number cannot join two people.
    current = [min(vs, key=lambda v: v.order).member for vs in by_member.values()]
    groups, pairs = matching.group(current)
    owner = {member_id: golden_id(tenant_id, g) for g in groups for member_id in g}
    possible = defaultdict(set)
    for a, b in pairs:
        possible[owner[a]].add(owner[b])
        possible[owner[b]].add(owner[a])

    return [
        survivor(tenant_id, [v for member_id in g for v in by_member[member_id]], sorted(possible[owner[g[0]]]))
        for g in groups
    ]


def load_version(row: dict, as_of: date) -> Version:
    return Version(normalize.member(row["payload"], as_of=as_of), row["snapshot_date"], row["content_hash"])
