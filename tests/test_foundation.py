import json
import logging

import pytest
from fastapi import HTTPException, Request

from app import auth, config
from app.logs import JsonFormatter


def test_health_and_ready(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").json() == {"status": "ready"}


def test_ready_fails_when_the_database_does(client, monkeypatch):
    def broken():
        raise RuntimeError("database down")

    monkeypatch.setattr(client.app.state.pool, "connection", broken)
    assert client.get("/ready").status_code == 503
    assert client.get("/health").status_code == 200


def test_tenants_come_from_the_configured_keys(conn):
    rows = conn.execute("SELECT tenant_id FROM tenants ORDER BY 1").fetchall()
    assert [r["tenant_id"] for r in rows] == ["othertenant", "pinecrest"]


def request_for(client):
    return Request({"type": "http", "app": client.app, "headers": []})


def test_the_key_decides_the_tenant_and_the_role(client):
    assert auth.reader(request_for(client), "Bearer pine-read") == "pinecrest"
    assert auth.writer(request_for(client), "Bearer other-write") == "othertenant"
    with pytest.raises(HTTPException) as denied:
        auth.writer(request_for(client), "Bearer pine-read")
    assert denied.value.status_code == 403


@pytest.mark.parametrize("header", [None, "", "Bearer ", "Bearer wrong", "Basic pine-read"])
def test_bad_keys_are_rejected(client, header):
    with pytest.raises(HTTPException) as denied:
        auth.reader(request_for(client), header)
    assert denied.value.status_code == 401


def test_a_malformed_key_setting_does_not_leak_the_secret(monkeypatch):
    monkeypatch.setenv("API_KEYS", "pinecrest:admin:top-secret")
    with pytest.raises(ValueError) as error:
        config.api_keys()
    assert "top-secret" not in str(error.value)


def test_logs_drop_fields_that_are_not_on_the_allow_list():
    record = logging.LogRecord("app", logging.INFO, "", 0, "request", None, None)
    record.route, record.phone = "/v1/members/lookup", "(407) 555-0100"
    assert "555" not in JsonFormatter().format(record)
    assert json.loads(JsonFormatter().format(record))["route"] == "/v1/members/lookup"
