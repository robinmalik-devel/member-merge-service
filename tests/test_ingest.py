from tests.conftest import OTHER, READ, WRITE, page, record, send


def versions(conn, tenant="pinecrest"):
    return conn.execute(
        "SELECT member_id, content_hash, snapshot_date FROM member_versions WHERE tenant_id = %s ORDER BY 1, 2",
        (tenant,),
    ).fetchall()


def counts(run):
    return {k: run[k] for k in ("received", "new_versions", "replayed", "dead_lettered")}


def test_replaying_a_file_changes_nothing(clean, conn):
    first = send(clean, record("T-1"), record("T-2"))
    before = versions(conn)
    second = send(clean, record("T-1"), record("T-2"))
    assert counts(first) == {"received": 2, "new_versions": 2, "replayed": 0, "dead_lettered": 0}
    assert counts(second) == {"received": 2, "new_versions": 0, "replayed": 2, "dead_lettered": 0}
    assert versions(conn) == before


def test_the_same_record_twice_in_one_file_is_stored_once(clean):
    assert counts(send(clean, record(), record())) == {
        "received": 2, "new_versions": 1, "replayed": 1, "dead_lettered": 0}


def test_key_order_does_not_make_a_new_version(clean):
    send(clean, record())
    assert send(clean, dict(reversed(record().items())))["new_versions"] == 0


def test_a_changed_record_is_kept_beside_the_old_one(clean, conn):
    send(clean, record())
    assert send(clean, record(risk_score=3.5))["new_versions"] == 1
    assert len(versions(conn)) == 2


def test_arrival_order_does_not_change_what_is_stored(clean, conn):
    send(clean, record(), snapshot="2026-12-11")
    send(clean, record(), snapshot="2026-12-04")
    late = versions(conn)
    conn.execute("TRUNCATE member_versions")
    conn.commit()
    send(clean, record(), snapshot="2026-12-04")
    send(clean, record(), snapshot="2026-12-11")
    assert versions(conn) == late


def test_bad_records_are_set_aside_once_and_good_ones_still_load(clean, conn):
    bad = [record(member_id=""), "not an object", {**record("T-9"), "first_name": "\u0000"}]
    run = send(clean, record("T-1"), *bad)
    assert counts(run) == {"received": 4, "new_versions": 1, "replayed": 0, "dead_lettered": 3}
    send(clean, record("T-1"), *bad)
    rows = conn.execute("SELECT reason FROM dead_letters ORDER BY 1").fetchall()
    assert [r["reason"] for r in rows] == ["missing first_name", "missing member_id", "record is not an object"]


def test_text_postgres_cannot_store_does_not_break_the_file(clean):
    run = send(clean, record("T-1", first_name="Ro\x00bert"), record("T-2", first_name="back\\u0000slash"))
    assert run["new_versions"] == 2
    raw = '{"snapshot_date":"2026-12-11","data":[{"member_id":"\\ud800"},{"member_id":"T-3","risk_score":NaN}]}'
    response = clean.post("/v1/ingest/members", content=raw, headers={**WRITE, "Content-Type": "application/json"})
    assert response.json()["dead_lettered"] == 2


def test_tenants_with_the_same_member_id_stay_apart(clean, conn):
    send(clean, record("T-1"))
    assert send(clean, record("T-1"), headers=OTHER)["new_versions"] == 1
    assert len(versions(conn)) == len(versions(conn, "othertenant")) == 1


CLAIM = {"member_id": "T-1", "code": "A1C-LAB", "service_date": "2026-10-26", "received_date": "2026-12-10", "note": "x"}


def test_claims_replay_safely_and_the_newest_receipt_wins(clean, conn):
    def post(*claims):
        return clean.post("/v1/ingest/claims", json={"data": list(claims)}, headers=WRITE).json()

    assert post(CLAIM)["new_versions"] == 1
    assert counts(post(CLAIM, {**CLAIM, "received_date": "2026-12-01"}))["new_versions"] == 0
    assert post({**CLAIM, "service_date": "soon"})["dead_lettered"] == 1
    rows = conn.execute("SELECT received_date::text AS received FROM claims").fetchall()
    assert rows == [{"received": "2026-12-10"}]


def test_only_a_write_key_can_ingest(clean):
    assert clean.post("/v1/ingest/members", json=page(record()), headers=READ).status_code == 403
    assert clean.post("/v1/ingest/members", json=page(record())).status_code == 401


def test_a_wrong_envelope_is_rejected_without_repeating_the_input(clean):
    response = clean.post("/v1/ingest/members", json={"data": "(555) 555-0101"}, headers=WRITE)
    assert response.status_code == 422
    assert "555" not in response.text
