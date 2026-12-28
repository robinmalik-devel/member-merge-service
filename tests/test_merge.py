from datetime import date
from itertools import permutations

import pytest

from app import matching, merge, normalize
from tests.conftest import OTHER, record, send

AS_OF = date(2026, 12, 17)


def version(member_id="T-1", snapshot="2026-12-11", **changes):
    raw = record(member_id, **changes)
    return merge.Version(normalize.member(raw, as_of=AS_OF), date.fromisoformat(snapshot), repr(sorted(raw.items())))


def people(*versions):
    return merge.build("pinecrest", versions)


def one(*versions):
    found = people(*versions)
    assert len(found) == 1
    return found[0]


# ---------- who is the same person ----------

@pytest.mark.parametrize("a, b", [("Bob", "Robert"), ("Kate", "Katherine"), ("Lupe", "Guadalupe"), ("José", "jose")])
def test_nicknames_and_accents_match(a, b):
    assert one(version("T-1", first_name=a), version("T-2", first_name=b)).member_ids == ["T-1", "T-2"]


@pytest.mark.parametrize("changes", [
    {"first_name": "Susan"}, {"last_name": "Other"}, {"birth_year": 1961}, {"sex": "F"}, {"phone": "(555) 555-0199"}])
def test_one_difference_is_enough_to_stay_separate(changes):
    assert len(people(version("T-1"), version("T-2", **changes))) == 2


def test_a_missing_phone_never_counts_as_a_match():
    found = people(version("T-1", phone="N/A"), version("T-2", phone="000-000-0000"))
    assert len(found) == 2
    assert all("possible_duplicate" in p.flags for p in found)
    assert found[0].possible_duplicates == [found[1].golden_id]


def test_an_ambiguous_nickname_does_not_chain_two_people_together():
    found = people(version("T-1", first_name="Patrick"), version("T-2", first_name="Pat"),
                   version("T-3", first_name="Patricia"))
    assert len(found) == 3 and all("possible_duplicate" in p.flags for p in found)


def test_every_nickname_entry_is_already_in_matching_form():
    for nickname, names in matching.NICKNAMES.items():
        assert all(matching.key(n) == n for n in [nickname, *names.split()])


# ---------- which value wins ----------

def test_the_newest_event_wins_even_if_it_arrives_first():
    new = version(care_manager="New", last_contact_at="2026-11-02T00:00:00Z")
    old = version(care_manager="Old", last_contact_at="2026-11-01T00:00:00Z", snapshot="2026-12-18")
    assert one(new, old).care_manager == one(old, new).care_manager == "New"


def test_times_are_compared_as_instants_not_as_text():
    # 23:30 at -05:00 is 04:30 UTC the next day, so it is later than 03:00Z.
    later = version(care_manager="Later", last_contact_at="2026-11-01T23:30:00-05:00")
    earlier = version(care_manager="Earlier", last_contact_at="2026-11-02T03:00:00Z")
    assert one(earlier, later).care_manager == "Later"


def test_a_future_date_never_wins():
    future = version(care_manager="Future", last_contact_at="2027-01-01T00:00:00Z", last_contact_outcome="reached")
    person = one(future, version(care_manager="Real"))
    assert (person.care_manager, person.last_contact_outcome) == ("Real", "voicemail")


def test_a_dated_record_beats_an_undated_one():
    undated = version("T-1", care_manager="Undated", last_contact_at=None, last_contact_outcome=None)
    assert one(undated, version("T-2", care_manager="Dated")).care_manager == "Dated"


def test_ties_go_to_the_newer_export_then_the_lowest_member_id():
    assert one(version(risk_score=1), version(risk_score=9, snapshot="2026-12-12")).risk_score == 9
    assert one(version("T-2", risk_score=9), version("T-1", risk_score=1)).risk_score == 1


def test_a_blank_does_not_erase_an_older_value_but_an_empty_gap_list_does():
    old = version(last_contact_at="2026-10-01T00:00:00Z")
    person = one(old, version(phone="N/A", open_gaps=[]))
    assert person.phone == "5555550101" and "phone_unusable" not in person.flags
    assert person.open_gaps == []


def test_any_opt_out_beats_a_newer_opt_in():
    old = version("T-1", outreach_opt_out="yes", last_contact_at="2026-01-01T00:00:00Z")
    person = one(old, version("T-2", outreach_opt_out="N"))
    assert person.opted_out and "opt_out_conflict" in person.flags
    assert person.sources["opted_out"]["member_id"] == "T-1"


def test_deceased_beats_a_newer_active():
    old = version("T-1", enrollment_status="deceased", last_contact_at="2026-01-01T00:00:00Z")
    assert one(old, version("T-2")).enrollment_status == "deceased"


def test_every_arrival_order_gives_the_same_person():
    versions = [version("T-1", risk_score=1), version("T-2", first_name="Bob", last_contact_at=None),
                version("T-1", phone="N/A", last_contact_at="2026-11-09T00:00:00Z"),
                version("T-2", first_name="Bob", outreach_opt_out="1", last_contact_at="2027-01-01T00:00:00Z")]
    results = [people(*order) for order in permutations(versions)]
    assert all(result == results[0] for result in results)


# ---------- saved results ----------

def saved(conn, tenant="pinecrest"):
    return conn.execute("SELECT * FROM golden_members WHERE tenant_id = %s ORDER BY golden_id", (tenant,)).fetchall()


def events(conn):
    return [(e["action"], e["member_ids"]) for e in
            conn.execute("SELECT action, member_ids FROM merge_events ORDER BY event_id").fetchall()]


def test_a_replay_leaves_golden_records_and_audit_untouched(clean, conn):
    files = [record("T-1"), record("T-2", first_name="Bob"), record("T-3", last_name="Other")]
    assert send(clean, *files)["golden_members"] == 2
    before = saved(conn), events(conn)
    conn.commit()
    assert send(clean, *files)["merged_records"] == 1
    assert (saved(conn), events(conn)) == before  # includes updated_at
    assert before[1] == [("merged", ["T-1", "T-2"])]


def test_a_correction_separates_people_and_is_audited(clean, conn):
    send(clean, record("T-1"), record("T-2", first_name="Bob"))
    send(clean, record("T-2", first_name="Susan"), snapshot="2026-12-12")
    assert [p["member_ids"] for p in saved(conn)] in ([["T-1"], ["T-2"]], [["T-2"], ["T-1"]])
    assert events(conn) == [("merged", ["T-1", "T-2"]), ("separated", ["T-1", "T-2"])]


def test_people_are_never_merged_across_tenants(clean, conn):
    send(clean, record("T-1"))
    send(clean, record("T-2", first_name="Bob"), headers=OTHER)
    assert len(saved(conn)) == len(saved(conn, "othertenant")) == 1
