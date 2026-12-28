from tests.conftest import OTHER, READ, WRITE, page, record, send


def test_the_status_page_is_public_and_shows_only_counts(clean):
    assert "Nothing has been ingested yet" in clean.get("/").text
    send(clean, record("T-1"), record("T-2", first_name="Bob", outreach_opt_out="Y"), record(""))
    response = clean.get("/")
    assert response.status_code == 200 and "Duplicates merged" in response.text
    for private in ("T-1", "Testcase", "Tester", "555"):
        assert private not in response.text


def test_a_missing_page_is_reported(clean):
    body = {**page(record()), "page": 1, "total_pages": 2}
    clean.post("/v1/ingest/members", json=body, headers=WRITE)
    assert "1 of 2 pages received. Some members are missing." in clean.get("/").text
    clean.post("/v1/ingest/members", json={**body, "page": 2, "data": []}, headers=WRITE)
    assert "2 of 2 pages received</p>" in clean.get("/").text


def test_counts_do_not_grow_on_replay_or_leak_between_tenants(clean):
    for _ in range(2):
        send(clean, record("T-1"), record("T-2", first_name="Bob"), record(""))
    totals = clean.get("/v1/status", headers=READ).json()["totals"]
    assert totals == {"source_records": 2, "golden_members": 1, "merged_records": 1, "opted_out": 0, "claims": 0,
                      "claims_without_a_member": 0, "dead_letters": 1}
    assert set(clean.get("/v1/status", headers=OTHER).json()["totals"].values()) == {0}


def test_audit_and_dead_letters(clean):
    send(clean, record("T-1"), record("T-2", first_name="Bob"), record(""))
    merges = clean.get("/v1/audit/merges", headers=READ).json()
    assert [(m["action"], m["member_ids"]) for m in merges] == [("merged", ["T-1", "T-2"])]
    assert clean.get("/v1/audit/merges", headers=OTHER).json() == []
    assert clean.get("/v1/dead-letters", headers=READ).status_code == 403
    assert clean.get("/v1/dead-letters", headers=WRITE).json()[0]["reason"] == "missing member_id"


def test_metrics_need_a_key_and_are_prometheus_text(clean):
    send(clean, record("T-1"))
    assert clean.get("/v1/metrics").status_code == 401
    assert "member_service_golden_members 1\n" in clean.get("/v1/metrics", headers=READ).text
