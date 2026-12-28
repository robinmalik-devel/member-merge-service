"""Tests run against a real Postgres, in a separate database that is rebuilt every run."""
import os

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

SERVER = os.environ.get("TEST_SERVER_URL", "postgresql://postgres:local@localhost:5433/postgres")
TEST_DB = "takehome_test"

os.environ["DATABASE_URL"] = make_conninfo(SERVER, dbname=TEST_DB)
os.environ["API_KEYS"] = "pinecrest:write:pine-write,pinecrest:read:pine-read,othertenant:write:other-write"

WRITE = {"Authorization": "Bearer pine-write"}
READ = {"Authorization": "Bearer pine-read"}
OTHER = {"Authorization": "Bearer other-write"}


@pytest.fixture(scope="session", autouse=True)
def database():
    with psycopg.connect(SERVER, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {TEST_DB}")


@pytest.fixture(scope="session")
def client(database):
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def conn(client):
    with client.app.state.pool.connection() as connection:
        yield connection


@pytest.fixture
def clean(client):
    """Empties every table except tenants."""
    with client.app.state.pool.connection() as connection:
        connection.execute("TRUNCATE ingest_runs, member_versions, claims, dead_letters, golden_members, member_links, merge_events")
    return client


def record(member_id="T-1", **changes):
    """A made-up member record in the export's shape."""
    return {
        "member_id": member_id, "first_name": "Robert", "last_name": "Testcase", "sex": "M",
        "birth_year": 1960, "preferred_language": "en", "phone": "(555) 555-0101",
        "care_manager": "Tester A.", "risk_score": 2.0, "open_gaps": ["GSD"],
        "last_contact_at": "2026-11-01T10:00:00Z", "last_contact_outcome": "voicemail",
        "outreach_opt_out": "N", "enrollment_status": "active", **changes,
    }


def page(*records, snapshot="2026-12-11"):
    return {"snapshot_date": snapshot, "page": 1, "total_pages": 1, "data": list(records)}


def send(client, *records, headers=WRITE, snapshot="2026-12-11"):
    response = client.post("/v1/ingest/members", json=page(*records, snapshot=snapshot), headers=headers)
    assert response.status_code == 200, response.text
    return response.json()
