"""Turns one raw export record into clean values, plus flags for anything doubtful.

A record is rejected (BadRecord) only when it cannot be identified. Everything else is kept
and flagged. Reasons and flags never contain the value itself, so they are safe to log.
"""
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timezone

OPTED_OUT = {"y", "yes", "true", "1"}
OPTED_IN = {"n", "no", "false", "0"}
ENROLLMENT = {"active", "pending", "deceased"}


class BadRecord(ValueError):
    """The record cannot be used. The message is safe to log."""


@dataclass(frozen=True)
class Member:
    member_id: str
    first_name: str
    last_name: str
    birth_year: int
    sex: str | None
    preferred_language: str | None
    phone: str | None  # ten digits, or None if unusable
    care_manager: str | None
    risk_score: float | None
    open_gaps: tuple[str, ...]
    last_contact_at: datetime | None  # always UTC
    last_contact_outcome: str | None
    opted_out: bool
    enrollment_status: str
    flags: tuple[str, ...]


def text(value) -> str | None:
    """Tidies spaces and gives accented letters one standard form, so "Engström" always matches."""
    if not isinstance(value, str):
        return None
    return " ".join(unicodedata.normalize("NFC", value).split()) or None


def required(raw: dict, name: str) -> str:
    value = text(raw.get(name))
    if value is None:
        raise BadRecord(f"missing {name}")
    return value


def clean_phone(value) -> str | None:
    digits = re.sub(r"\D", "", value) if isinstance(value, str) else ""
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    # Rejects short numbers and placeholders such as 000-000-0000.
    return digits if len(digits) == 10 and len(set(digits)) > 1 else None


def clean_timestamp(value) -> datetime | None:
    """UTC time, or None if missing or unusable. A time without an offset is ambiguous."""
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (AttributeError, ValueError, OverflowError):
        return None


def clean_date(value, name: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise BadRecord(f"unusable {name}") from None


def clean_opt_out(value, flags: list[str]) -> bool:
    word = str(value).strip().lower() if value is not None else ""
    if word in OPTED_OUT:
        return True
    if word in OPTED_IN:
        return False
    if not word:
        flags.append("opt_out_blank")
        return False
    # Unknown wording: assume opted out, because a wrong call is worse than a missed one.
    flags.append("opt_out_unrecognised")
    return True


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def member(raw, *, as_of: date) -> Member:
    if not isinstance(raw, dict):
        raise BadRecord("record is not an object")
    member_id = required(raw, "member_id")
    first_name, last_name = required(raw, "first_name"), required(raw, "last_name")
    birth_year = raw.get("birth_year")
    if not isinstance(birth_year, int) or not 1900 <= birth_year <= as_of.year:
        raise BadRecord("unusable birth_year")

    flags: list[str] = []
    phone = clean_phone(raw.get("phone"))
    if phone is None:
        flags.append("phone_unusable")

    contact = clean_timestamp(raw.get("last_contact_at"))
    if raw.get("last_contact_at") and contact is None:
        flags.append("contact_time_unusable")
    if contact and contact.date() > as_of:
        flags.append("contact_time_in_future")

    gaps = raw.get("open_gaps")
    if not isinstance(gaps, list) or not all(isinstance(g, str) for g in gaps):
        gaps = []
        flags.append("open_gaps_unusable")

    risk = raw.get("risk_score")
    if not is_number(risk):
        risk = None
        flags.append("risk_score_unusable")

    status = (text(raw.get("enrollment_status")) or "").lower()
    if status not in ENROLLMENT:
        status = "unknown"
        flags.append("enrollment_unrecognised")

    return Member(
        member_id=member_id,
        first_name=first_name,
        last_name=last_name,
        birth_year=birth_year,
        sex=text(raw.get("sex")),
        preferred_language=text(raw.get("preferred_language")),
        phone=phone,
        care_manager=text(raw.get("care_manager")),
        risk_score=float(risk) if risk is not None else None,
        open_gaps=tuple(sorted({g.strip().upper() for g in gaps if g.strip()})),
        last_contact_at=contact,
        last_contact_outcome=text(raw.get("last_contact_outcome")),
        opted_out=clean_opt_out(raw.get("outreach_opt_out"), flags),
        enrollment_status=status,
        flags=tuple(flags),
    )


def claim(raw) -> tuple[str, str, date, date, str]:
    """(member_id, code, service_date, received_date, note)"""
    if not isinstance(raw, dict):
        raise BadRecord("record is not an object")
    return (
        required(raw, "member_id"),
        required(raw, "code").upper(),
        clean_date(raw.get("service_date"), "service_date"),
        clean_date(raw.get("received_date"), "received_date"),
        text(raw.get("note")) or "",
    )
