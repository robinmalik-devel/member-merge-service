"""Connection pool and start-up schema."""
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = Path(__file__).with_name("schema.sql")
SCHEMA_LOCK = 4859  # stops two instances from creating tables at the same moment


def open_pool(url: str) -> ConnectionPool:
    pool = ConnectionPool(
        url,
        min_size=1,
        max_size=10,
        timeout=5,
        # Check a connection before use, so a database restart does not surface as errors.
        check=ConnectionPool.check_connection,
        kwargs={"row_factory": dict_row, "connect_timeout": 5},
        open=False,
    )
    pool.open(wait=True, timeout=20)
    return pool


def migrate(pool: ConnectionPool, tenant_ids: set[str]) -> None:
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,))
        conn.execute(SCHEMA.read_text())
        for tenant_id in sorted(tenant_ids):
            conn.execute(
                "INSERT INTO tenants (tenant_id) VALUES (%s) ON CONFLICT DO NOTHING",
                (tenant_id,),
            )
