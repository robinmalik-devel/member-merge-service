"""Saves golden records. Rows that did not change are not touched, so a replay writes nothing."""
from dataclasses import asdict, fields
from datetime import date
from uuid import UUID

from psycopg import Connection, sql
from psycopg.types.json import Jsonb

from app import matching, merge

COLUMNS = [f.name for f in fields(merge.Golden)]
_VALUES = [c for c in COLUMNS if c != "golden_id"]
UPSERT = sql.SQL(
    """INSERT INTO golden_members AS g (tenant_id, {columns}) VALUES (%(tenant_id)s, {params})
       ON CONFLICT (tenant_id, golden_id) DO UPDATE SET {updates}, updated_at = now()
       WHERE ({old}) IS DISTINCT FROM ({new})"""
).format(
    columns=sql.SQL(", ").join(map(sql.Identifier, COLUMNS)),
    params=sql.SQL(", ").join(map(sql.Placeholder, COLUMNS)),
    updates=sql.SQL(", ").join(sql.SQL("{0} = EXCLUDED.{0}").format(sql.Identifier(c)) for c in _VALUES),
    old=sql.SQL(", ").join(sql.SQL("g.{}").format(sql.Identifier(c)) for c in _VALUES),
    new=sql.SQL(", ").join(sql.SQL("EXCLUDED.{}").format(sql.Identifier(c)) for c in _VALUES),
)


def rebuild(conn: Connection, tenant_id: str, run_id: UUID, as_of: date) -> dict:
    """Recalculates one tenant. The caller holds the tenant lock and an open transaction."""
    rows = conn.execute(
        "SELECT payload, snapshot_date, content_hash FROM member_versions WHERE tenant_id = %s", (tenant_id,)
    ).fetchall()
    people = merge.build(tenant_id, [merge.load_version(row, as_of) for row in rows])

    def joined() -> set[tuple[str, ...]]:
        found = conn.execute(
            "SELECT array_agg(member_id ORDER BY member_id) AS ids FROM member_links WHERE tenant_id = %s "
            "GROUP BY golden_id HAVING count(*) > 1", (tenant_id,)).fetchall()
        return {tuple(row["ids"]) for row in found}

    before = joined()
    with conn.cursor() as cursor:
        cursor.executemany(UPSERT, [
            {**asdict(p), "tenant_id": tenant_id, "sources": Jsonb(p.sources)} for p in people])
        cursor.executemany(
            """INSERT INTO member_links AS l (tenant_id, member_id, golden_id) VALUES (%s, %s, %s)
               ON CONFLICT (tenant_id, member_id) DO UPDATE SET golden_id = EXCLUDED.golden_id
               WHERE l.golden_id <> EXCLUDED.golden_id""",
            [(tenant_id, member_id, p.golden_id) for p in people for member_id in p.member_ids])
    # Links were moved first, so this only removes people who no longer have any source record.
    conn.execute("DELETE FROM golden_members WHERE tenant_id = %s AND golden_id <> ALL(%s)",
                 (tenant_id, [p.golden_id for p in people]))
    after = joined()
    for action, sets in (("separated", before - after), ("merged", after - before)):
        for member_ids in sorted(sets):
            conn.execute(
                "INSERT INTO merge_events (tenant_id, action, member_ids, rule, run_id) VALUES (%s, %s, %s, %s, %s)",
                (tenant_id, action, list(member_ids), matching.RULE, run_id))
    return {"golden_members": len(people), "merged_records": sum(len(p.member_ids) - 1 for p in people)}
