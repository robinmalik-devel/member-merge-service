import io
from datetime import date, datetime, timezone

import pytest

from app import outreach
from app.logs import log
from tests.conftest import OTHER, READ, WRITE, record, send


def person(member_id="T-1", **changes):
    return {
        "member_ids": [member_id], "open_gaps": ["GSD"], "risk_score": 2.0, "opted_out": False,
        "enrollment_status": "active", "phone": "5555550101", "last_contact_outcome": "voicemail",
        "last_contact_at": datetime(2026, 11, 1, tzinfo=timezone.utc), "care_manager": "Tester A.",
        "preferred_language": "en", **changes,
    }


def order(*people):
    return [p["member_ids"][0] for p in outreach.worklist(people)[0]]


# ---------- order ----------

def test_more_gaps_beats_higher_risk():
    assert order(person("risky", risk_score=4.0), person("gaps", open_gaps=["GSD", "COL-E"], risk_score=0.5)) == ["gaps", "risky"]


def test_then_higher_risk_beats_a_longer_wait():
    assert order(person("waited", last_contact_at=None), person("risky", risk_score=2.1)) == ["risky", "waited"]


def test_then_longest_since_contact_with_never_first():
    recent = person("recent", last_contact_at=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert order(recent, person("older"), person("never", last_contact_at=None)) == ["never", "older", "recent"]


def test_full_ties_always_give_the_same_order():
    assert order(person("b"), person("a")) == order(person("a"), person("b")) == ["a", "b"]


def test_a_missing_risk_score_sorts_last_instead_of_failing():
    assert order(person("unknown", risk_score=None), person("known", risk_score=0.1)) == ["known", "unknown"]


# ---------- who may be called ----------

@pytest.mark.parametrize("changes, reason", [
    ({"opted_out": True}, "opted_out"), ({"enrollment_status": "pending"}, "not_active"),
    ({"enrollment_status": "deceased"}, "not_active"), ({"enrollment_status": "unknown"}, "not_active"),
    ({"phone": None}, "no_usable_phone"), ({"last_contact_outcome": "wrong_number"}, "wrong_number"),
    ({"open_gaps": []}, "no_open_gaps"),
])
def test_people_who_must_not_be_called_are_left_out_and_counted(changes, reason):
    assert outreach.worklist([person(**changes)]) == ([], {reason: 1})


def test_a_claim_is_a_hint_only_in_the_same_measure_year():
    def hints(code, day):
        return outreach.gaps_to_verify(person(), [{"code": code, "service_date": day}], date(2026, 12, 17))

    assert hints("A1C-LAB", date(2026, 10, 26)) == ["GSD"]
    assert hints("A1C-LAB", date(2025, 10, 26)) == []
    assert hints("FLU", date(2026, 10, 26)) == []


# ---------- through the API ----------

def get(client, path, headers=READ, **params):
    return client.get(path, params=params, headers=headers)


def find(client, member_id, headers=READ):
    return client.post("/v1/members/lookup", json={"member_id": member_id}, headers=headers)


def test_either_source_id_finds_the_same_person(clean):
    send(clean, record("T-1"), record("T-2", first_name="Bob"))
    first, second = find(clean, "T-1"), find(clean, "T-2")
    assert first.json() == second.json()
    assert first.json()["member_ids"] == ["T-1", "T-2"]
    assert first.headers["Cache-Control"] == "no-store"


def test_an_opted_out_person_is_visible_but_never_callable(clean):
    # The opt-out is on the older of two records for the same person.
    send(clean, record("T-1", outreach_opt_out="Y", last_contact_at="2026-01-01T00:00:00Z"), record("T-2", first_name="Bob"))
    found = find(clean, "T-2").json()
    assert found["contactable"] is False and found["blocked_by"] == ["opted_out"] and found["phone"] is None
    work = get(clean, "/v1/worklist", care_manager="Tester A.").json()
    assert work["worklist"] == [] and work["left_out"] == {"opted_out": 1}
    assert get(clean, "/v1/members", care_manager="Tester A.", contactable=False).json()["total"] == 1


def test_a_claim_flags_the_gap_but_does_not_close_it(clean):
    send(clean, record("T-1"))
    claim = {"member_id": "T-1", "code": "A1C-LAB", "service_date": "2026-10-26", "received_date": "2026-12-10"}
    clean.post("/v1/ingest/claims", json={"data": [claim]}, headers=WRITE)
    entry = get(clean, "/v1/worklist", care_manager="Tester A.").json()["worklist"][0]
    assert entry["open_gaps"] == ["GSD"] and entry["gaps_to_verify"] == ["GSD"] and entry["rank"] == 1


def test_search_only_returns_that_care_manager_and_pages(clean):
    send(clean, *[record(f"T-{i}", last_name=f"Name{i}") for i in range(3)], record("T-9", care_manager="Engström K."))
    found = get(clean, "/v1/members", care_manager="Tester A.", limit=2, offset=2).json()
    assert found["total"] == 3 and [m["last_name"] for m in found["members"]] == ["Name2"]
    decomposed = "Engstro\u0308m K."  # the same name, typed with a separate accent
    assert get(clean, "/v1/members", care_manager=decomposed).json()["total"] == 1


def test_an_unknown_care_manager_is_an_error_not_an_empty_list(clean):
    send(clean, record())
    response = get(clean, "/v1/worklist", care_manager="Nobody")
    assert response.status_code == 404 and response.json()["detail"]["care_managers"] == ["Tester A."]


def test_another_tenant_sees_nothing(clean):
    send(clean, record("T-1"))
    assert find(clean, "T-1", OTHER).status_code == 404
    for path in ("/v1/members", "/v1/worklist"):
        response = get(clean, path, OTHER, care_manager="Tester A.")
        assert response.status_code == 404 and response.json()["detail"]["care_managers"] == []


def test_reading_needs_a_key(clean):
    assert clean.post("/v1/members/lookup", json={"member_id": "T-1"}).status_code == 401
    assert clean.get("/v1/worklist", params={"care_manager": "x"}).status_code == 401


def test_logs_never_contain_member_data(clean, monkeypatch):
    written = io.StringIO()
    monkeypatch.setattr(log.handlers[0], "stream", written)
    send(clean, record("T-SECRET", last_name="Hiddenname"), record(""))
    find(clean, "T-SECRET")
    get(clean, "/v1/members", care_manager="Tester A.")
    clean.post("/v1/members/lookup", json={"member_id": ["Hiddenname"]}, headers=READ)
    output = written.getvalue()
    assert '"route": "/v1/members/lookup"' in output
    for private in ("T-SECRET", "Hiddenname", "Robert", "555"):
        assert private not in output
