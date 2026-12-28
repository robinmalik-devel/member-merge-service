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
