"""Who may be called, and in what order. Pure functions, so the rules are easy to change.

Enforced here for every endpoint: no agent can skip the opt-out check.
"""
from collections.abc import Iterable
from datetime import date, datetime, timezone

NEVER = datetime.min.replace(tzinfo=timezone.utc)

# A claim that suggests an open gap may already be met. It is only a hint: claims can be
# corrected, and GSD also depends on the lab result. So it never closes a gap by itself.
CLAIM_HINTS = {"A1C-LAB": "GSD"}


def blocked_by(person: dict) -> list[str]:
    """Every reason this person must not be called. Empty means they may be."""
    reasons = []
    if person["opted_out"]:
        reasons.append("opted_out")
    if person["enrollment_status"] != "active":
        reasons.append("not_active")
    if person["phone"] is None:
        reasons.append("no_usable_phone")
    if person["last_contact_outcome"] == "wrong_number":
        reasons.append("wrong_number")
    if not person["open_gaps"]:
        reasons.append("no_open_gaps")
    return reasons


def priority(person: dict) -> tuple:
    """Sorts the most urgent first: most open gaps, highest risk, longest since contact.

    ASSUMPTION: no priority rule was agreed at kickoff. Never contacted counts as the
    longest wait. The member ID makes the order identical every time.
    """
    return (
        -len(person["open_gaps"]),
        -(person["risk_score"] or 0),
        person["last_contact_at"] or NEVER,
        person["member_ids"][0],
    )


def explain(person: dict, as_of: date) -> str:
    gaps, risk, contact = len(person["open_gaps"]), person["risk_score"], person["last_contact_at"]
    waited = f"last contact {(as_of - contact.date()).days} days ago" if contact else "no usable contact date"
    return f"{gaps} open gap{'s' if gaps != 1 else ''}, risk {risk if risk is not None else 'unknown'}, {waited}"


def gaps_to_verify(person: dict, claims: Iterable[dict], as_of: date) -> list[str]:
    """Open gaps that a claim from this measure year suggests may already be met."""
    hinted = {CLAIM_HINTS.get(c["code"]) for c in claims if c["service_date"].year == as_of.year}
    return [gap for gap in person["open_gaps"] if gap in hinted]


def worklist(people: Iterable[dict]) -> tuple[list[dict], dict[str, int]]:
    """(callable people in order, how many were left out for each reason)"""
    callable_people, left_out = [], {}
    for person in people:
        reasons = blocked_by(person)
        if not reasons:
            callable_people.append(person)
        for reason in reasons:
            left_out[reason] = left_out.get(reason, 0) + 1
    return sorted(callable_people, key=priority), dict(sorted(left_out.items()))
