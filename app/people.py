"""Read queries. Every one filters by tenant_id."""
from collections import defaultdict

from psycopg import Connection

COLUMNS = """g.golden_id, g.first_name, g.last_name, g.birth_year, g.sex, g.preferred_language, g.phone,
             g.care_manager, g.risk_score, g.open_gaps, g.last_contact_at, g.last_contact_outcome, g.opted_out,
             g.enrollment_status, g.member_ids, g.flags, g.possible_duplicates, g.sources"""


def _with_claims(conn: Connection, tenant_id: str, people: list[dict]) -> list[dict]:
    found = conn.execute(
        """SELECT l.golden_id, c.code, c.service_date, c.received_date
           FROM claims c JOIN member_links l USING (tenant_id, member_id)
           WHERE c.tenant_id = %s AND l.golden_id = ANY(%s) ORDER BY c.service_date DESC, c.code""",
        (tenant_id, [p["golden_id"] for p in people]),
    ).fetchall()
    claims = defaultdict(list)
    for claim in found:
        claims[claim.pop("golden_id")].append(claim)
    return [{**p, "recent_claims": claims[p["golden_id"]]} for p in people]


def by_member_id(conn: Connection, tenant_id: str, member_id: str) -> dict | None:
    """Any source record's ID finds the whole person."""
    rows = conn.execute(
        f"""SELECT {COLUMNS} FROM member_links l JOIN golden_members g USING (tenant_id, golden_id)
            WHERE l.tenant_id = %s AND l.member_id = %s""", (tenant_id, member_id)).fetchall()
    return _with_claims(conn, tenant_id, rows)[0] if rows else None


def by_care_manager(conn: Connection, tenant_id: str, care_manager: str) -> list[dict]:
    rows = conn.execute(
        f"SELECT {COLUMNS} FROM golden_members g WHERE g.tenant_id = %s AND g.care_manager = %s "
        "ORDER BY g.last_name, g.first_name, g.golden_id", (tenant_id, care_manager)).fetchall()
    return _with_claims(conn, tenant_id, rows)


def everyone(conn: Connection, tenant_id: str) -> list[dict]:
    rows = conn.execute(f"SELECT {COLUMNS} FROM golden_members g WHERE g.tenant_id = %s", (tenant_id,)).fetchall()
    return _with_claims(conn, tenant_id, rows)


def care_managers(conn: Connection, tenant_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT care_manager FROM golden_members WHERE tenant_id = %s AND care_manager IS NOT NULL ORDER BY 1",
        (tenant_id,)).fetchall()
    return [row["care_manager"] for row in rows]
