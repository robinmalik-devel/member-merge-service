from datetime import date, datetime, timezone
from itertools import product

import pytest

from app import config, outreach
from tests.conftest import OTHER, READ, record, send
from tests.test_outreach import get, person

BOOSTED, NORMAL = "2026-12-17", "2026-11-01"


@pytest.mark.parametrize("day, left, multiplier", [
    (date(2026, 12, 1), 30, 1.0),  # exactly 30 days is not under 30
    (date(2026, 12, 2), 29, 1.5),
    (date(2026, 12, 17), 14, 1.5),
    (date(2026, 12, 31), 0, 1.5),
    (date(2027, 1, 1), 364, 1.0),  # a new measure year starts without the boost
])
def test_the_boost_starts_under_30_days(day, left, multiplier):
    assert outreach.days_left(day) == left and outreach.boost(day) == multiplier


def test_the_score_gives_the_same_order_as_the_worklist():
    gaps = [["GSD"], ["GSD", "COL-E"], ["GSD", "COL-E", "BCS-E"]]
    contacts = [None, datetime(2026, 9, 1, tzinfo=timezone.utc), datetime(2026, 12, 1, tzinfo=timezone.utc)]
    people = [person(f"T-{i:02}", open_gaps=g, risk_score=r, last_contact_at=c)
              for i, (g, r, c) in enumerate(product(gaps, [None, 0.5, 4.04, 9.5], contacts))]
    expected = [p["member_ids"] for p in outreach.worklist(people)[0]][:20]
    for day in (NORMAL, BOOSTED):
        assert [p["member_ids"] for p in outreach.today(people, date.fromisoformat(day))["Tester A."]] == expected


def lists(client, headers=READ, **params):
    """{care manager: members} from the API."""
    response = get(client, "/v1/today-20", headers, **params)
    assert response.status_code == 200, response.text
    return {found["care_manager"]: found["members"] for found in response.json()["lists"]}


def test_only_the_top_20_callable_people_are_returned(clean):
    send(clean, *[record(f"T-{i:02}", last_name=f"Name{i}", risk_score=i / 10) for i in range(25)],
         record("T-90", last_name="Optout", risk_score=9, outreach_opt_out="Y"),
         record("T-91", last_name="Wrong", risk_score=9, last_contact_outcome="wrong_number"))
    members = lists(clean)["Tester A."]
    assert [m["member_ids"] for m in members] == [[f"T-{i:02}"] for i in range(24, 4, -1)]
    assert [m["rank"] for m in members] == list(range(1, 21))


def first(body):
    return body["lists"][0]["members"][0]


def test_people_loaded_before_the_deadline_are_boosted_without_a_reload(clean):
    send(clean, record("T-1", risk_score=2.0))
    before = get(clean, "/v1/today-20", as_of=NORMAL).json()
    after = get(clean, "/v1/today-20", as_of=BOOSTED).json()
    assert (before["deadline_boost"], first(before)["score"]) == (1.0, 12.0)
    assert (after["deadline_boost"], first(after)["score"]) == (1.5, 18.0)
    assert first(before)["base_score"] == first(after)["base_score"] == 12.0


def test_each_care_manager_gets_their_own_20(clean):
    for name in ("A", "B"):
        send(clean, *[record(f"{name}-{i:02}", last_name=f"{name}{i}", care_manager=f"Tester {name}.") for i in range(22)])
    assert {name: len(found) for name, found in lists(clean).items()} == {"Tester A.": 20, "Tester B.": 20}
    assert list(lists(clean, care_manager="Tester B.")) == ["Tester B."]
    assert get(clean, "/v1/today-20", care_manager="Nobody").status_code == 404


def test_duplicates_of_one_person_appear_once_across_all_lists(clean):
    send(clean, record("T-1"), record("T-2", first_name="Bob", care_manager="Tester B."))
    assert sum(len(found) for found in lists(clean).values()) == 1


# ---------- Spanish-speaking callers ----------

def spanish_people():
    return [person("T-1", care_manager="A", preferred_language="es"), person("T-2", care_manager="A"),
            person("T-3", care_manager="B"), person("T-4", care_manager="C"), person("T-5", care_manager="C")]


def test_spanish_speakers_go_to_the_shortest_list_of_someone_who_speaks_it():
    found = outreach.today(spanish_people(), date(2026, 12, 17), {"B", "C", "Not on the plan"})
    assert {name: [p["member_ids"][0] for p in ps] for name, ps in found.items()} == {
        "A": ["T-2"], "B": ["T-1", "T-3"], "C": ["T-4", "T-5"]}
    moved = found["B"][0]
    assert moved["care_manager"] == "A" and moved["needs_spanish_caller"] is False


def test_they_stay_put_if_their_own_care_manager_speaks_spanish():
    found = outreach.today(spanish_people(), date(2026, 12, 17), {"A", "B"})
    assert [p["member_ids"][0] for p in found["A"]] == ["T-1", "T-2"]


def test_without_a_known_spanish_speaker_they_stay_and_are_marked():
    found = outreach.today(spanish_people(), date(2026, 12, 17))
    assert [(p["member_ids"][0], p["needs_spanish_caller"]) for p in found["A"]] == [("T-1", True), ("T-2", False)]


def test_the_speaker_setting_is_read_per_tenant(monkeypatch):
    monkeypatch.setenv("SPANISH_SPEAKERS", "pinecrest:Tester A.; Tester  B.,othertenant:Tester C.")
    assert config.spanish_speakers() == {"pinecrest": {"Tester A.", "Tester B."}, "othertenant": {"Tester C."}}


def test_the_morning_worklist_is_unchanged(clean):
    send(clean, record("T-1"))
    entry = get(clean, "/v1/worklist", care_manager="Tester A.").json()["worklist"][0]
    assert "score" not in entry and entry["why"] == "1 open gap, risk 2.0, last contact 46 days ago"


def test_other_tenants_and_missing_keys_get_nothing(clean):
    send(clean, record("T-1"))
    assert lists(clean, OTHER) == {}
    assert clean.get("/v1/today-20").status_code == 401
    assert get(clean, "/v1/today-20", as_of="soon").status_code == 422
