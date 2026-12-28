"""Stores export files. Sending the same file again, in any order, changes nothing.

Each file is one transaction: it is stored completely or not at all, so a failed request
can simply be sent again.
"""
import hashlib
import json
import uuid
from datetime import date, datetime, timezone

from psycopg import Connection

from app import golden, normalize
from app.logs import log


def scrub(value):
    """Removes characters Postgres cannot store: NULs and broken Unicode."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, dict):
        return {scrub(k): scrub(v) for k, v in value.items()}
    return value


def canonical(value) -> str:
    """The same content always gives the same text, whatever the key order."""
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except ValueError:  # NaN or Infinity, which Postgres cannot store as JSON
        return json.dumps({"unstorable": repr(value)})


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _lock_tenant(conn: Connection, tenant_id: str) -> None:
    """One ingest at a time per tenant. Other tenants are not held up."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (tenant_id,))


def _dead_letter(conn, tenant_id, kind, run_id, rejected: list[tuple[str, str]]) -> None:
    for payload, reason in rejected:
        conn.execute(
            """INSERT INTO dead_letters (tenant_id, kind, payload_hash, reason, payload, first_run_id)
               VALUES (%s, %s, %s, %s, %s::jsonb, %s) ON CONFLICT DO NOTHING""",
            (tenant_id, kind, digest(payload), reason, payload, run_id),
        )


def _finish(conn, tenant_id, kind, body, run_id, started, new, dead) -> dict:
    received = len(body["data"])
    run = {
        "run_id": str(run_id),
        "kind": kind,
        "received": received,
        "new_versions": new,
        "replayed": received - new - dead,
        "dead_lettered": dead,
    }
    conn.execute(
        """INSERT INTO ingest_runs (tenant_id, run_id, kind, file_sha256, snapshot_date, page,
                                    total_pages, received, new_versions, replayed, dead_lettered, started_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (tenant_id, run_id, kind, digest(canonical(body)), body.get("snapshot_date"), body.get("page"),
         body.get("total_pages"), received, new, run["replayed"], dead, started),
    )
    return run


def members(conn: Connection, tenant_id: str, body: dict, *, as_of: date) -> dict:
    run_id, started = uuid.uuid4(), datetime.now(timezone.utc)
    versions: dict[tuple[str, str], str] = {}
    rejected = []
    for raw in scrub(body["data"]):
        payload = canonical(raw)
        try:
            member_id = normalize.member(raw, as_of=as_of).member_id
            versions[member_id, digest(payload)] = payload
        except normalize.BadRecord as error:
            rejected.append((payload, str(error)))

    with conn.transaction():
        _lock_tenant(conn, tenant_id)
        rows = conn.execute(
            """INSERT INTO member_versions AS v
                      (tenant_id, member_id, content_hash, payload, snapshot_date, first_run_id)
               SELECT %s, m, h, p::jsonb, %s, %s FROM unnest(%s::text[], %s::text[], %s::text[]) AS t(m, h, p)
               ON CONFLICT (tenant_id, member_id, content_hash)
               DO UPDATE SET snapshot_date = GREATEST(v.snapshot_date, EXCLUDED.snapshot_date)
               RETURNING (xmax = 0) AS inserted""",
            (tenant_id, body["snapshot_date"], run_id, [k[0] for k in versions], [k[1] for k in versions],
             list(versions.values())),
        ).fetchall()
        _dead_letter(conn, tenant_id, "members", run_id, rejected)
        new = sum(r["inserted"] for r in rows)
        run = _finish(conn, tenant_id, "members", body, run_id, started, new, len(rejected))
        run.update(golden.rebuild(conn, tenant_id, run_id, as_of))
    log.info("ingest finished", extra={"tenant_id": tenant_id, **run})
    return run


def claims(conn: Connection, tenant_id: str, body: dict) -> dict:
    run_id, started = uuid.uuid4(), datetime.now(timezone.utc)
    accepted, rejected = [], []
    for raw in scrub(body["data"]):
        try:
            accepted.append(normalize.claim(raw))
        except normalize.BadRecord as error:
            rejected.append((canonical(raw), str(error)))

    with conn.transaction():
        _lock_tenant(conn, tenant_id)
        new = 0
        for row in accepted:
            result = conn.execute(
                """INSERT INTO claims AS c (tenant_id, member_id, code, service_date, received_date, note)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (tenant_id, member_id, code, service_date)
                   DO UPDATE SET received_date = EXCLUDED.received_date, note = EXCLUDED.note
                   WHERE (EXCLUDED.received_date, EXCLUDED.note) > (c.received_date, c.note)""",
                (tenant_id, *row),
            )
            new += result.rowcount
        _dead_letter(conn, tenant_id, "claims", run_id, rejected)
        run = _finish(conn, tenant_id, "claims", body, run_id, started, new, len(rejected))
    log.info("ingest finished", extra={"tenant_id": tenant_id, **run})
    return run
