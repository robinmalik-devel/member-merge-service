"""Who may be called, and in what order. Pure functions, so the rules are easy to change.

Enforced here for every endpoint: no agent can skip the opt-out check.
"""
from collections.abc import Iterable
from datetime import date, datetime, timezone

NEVER = datetime.min.replace(tzinfo=timezone.utc)

# A claim that suggests an open gap may already be met. It is only a hint: claims can be
# corrected, and GSD also depends on the lab result. So it never closes a gap by itself.
CLAIM_HINTS = {"A1C-LAB": "GSD"}

# Agreed with Maya: one flat multiplier for everyone, once under 30 days remain.
DEADLINE_BOOST = 1.5
BOOST_UNDER_DAYS = 30
TODAY_SIZE = 20

PRIORITY_RULE = (
    "Score = open gaps x 10 + risk score. Ties go to whoever has waited longest since contact, "
    "then to the lowest member ID. This order is an assumption, not an agreed formula."
)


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


def score(person: dict) -> float:
    """The same order as `priority`, as one number that a multiplier can be applied to.

    Risk is capped just below 10 so that it can never outweigh an extra gap.
    """
    return len(person["open_gaps"]) * 10 + min(person["risk_score"] or 0, 9.99)


def days_left(as_of: date) -> int:
    """Days until the measure year ends on 31 December."""
    return (date(as_of.year, 12, 31) - as_of).days


def boost(as_of: date) -> float:
    return DEADLINE_BOOST if days_left(as_of) < BOOST_UNDER_DAYS else 1.0


def today(people: Iterable[dict], as_of: date, spanish_speakers: Iterable[str] = ()) -> dict[str | None, list[dict]]:
    """Up to 20 people to call today for each care manager, with the deadline boost.

    People who prefer Spanish go to a care manager who speaks it, whoever has the shortest
    list so far. This is for the day only: `care_manager` still names who they belong to.
    If nobody is known to speak Spanish they stay where they are, marked for a Spanish caller.

    Scores are worked out on every request and never stored, so everyone already loaded
    is right as soon as a rule changes.
    """
    people = list(people)
    lists: dict[str | None, list[dict]] = {p["care_manager"]: [] for p in people}
    speakers = sorted(set(spanish_speakers) & {name for name in lists if name})
    multiplier = boost(as_of)
    to_route = []

    ordered, _ = worklist(people)
    for person in ordered:
        spanish = person["preferred_language"] == "es"
        entry = {**person, "base_score": score(person), "score": score(person) * multiplier,
                 "needs_spanish_caller": spanish and person["care_manager"] not in speakers}
        if entry["needs_spanish_caller"] and speakers:
            to_route.append(entry)
        else:
            lists[person["care_manager"]].append(entry)
    for entry in to_route:  # after everyone else, so list lengths are already known
        caller = min(speakers, key=lambda name: (len(lists[name]), name))
        lists[caller].append({**entry, "needs_spanish_caller": False})

    return {name: sorted(found, key=lambda p: (-p["score"], priority(p)))[:TODAY_SIZE] for name, found in lists.items()}


def explain(person: dict, as_of: date) -> str:
    gaps, risk, contact = len(person["open_gaps"]), person["risk_score"], person["last_contact_at"]
    if contact is None:
        waited = "no usable contact date"
    elif contact.date() > as_of:  # only when replaying an earlier date
        waited = "contacted after this date"
    else:
        waited = f"last contact {(as_of - contact.date()).days} days ago"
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
