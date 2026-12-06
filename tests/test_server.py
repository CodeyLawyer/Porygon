import asyncio
import json
import logging

import pytest
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

import auth
import server
import store


async def inner_app(scope, receive, send):
    if scope["type"] != "http":
        return
    body = b""
    more = True
    while more:
        msg = await receive()
        body += msg.get("body", b"")
        more = msg.get("more_body", False)
    await PlainTextResponse("inner:" + str(len(body)))(scope, receive, send)


@pytest.fixture
def keys(tmp_path):
    ks = auth.KeyStore(tmp_path / "keys.json")
    return ks, ks.create("anna"), ks.create("ben")


def client(ks, **limits):
    for name, value in limits.items():
        setattr(server, name, value)
    return TestClient(server.ApiKeyMiddleware(inner_app, ks))


def test_deny_by_default_and_public_paths(keys):
    ks, ka, _ = keys
    c = client(ks)
    assert c.get("/health").text.startswith("inner")
    assert c.get("/").text.startswith("inner")
    assert c.get("/status").text.startswith("inner")
    assert c.get("/mcp").status_code == 401
    assert c.get("/anything-else").status_code == 401
    assert c.get("/mcp", headers={"x-api-key": "wrong"}).status_code == 401
    assert c.get("/mcp", headers={"x-api-key": ka}).status_code == 200
    assert c.get("/mcp", headers={"Authorization": f"Bearer {ka}"}).status_code == 200


def test_revoked_key_stops_working_without_restart(keys):
    ks, ka, kb = keys
    c = client(ks)
    assert c.get("/mcp", headers={"x-api-key": kb}).status_code == 200
    ks.revoke("ben")
    assert c.get("/mcp", headers={"x-api-key": kb}).status_code == 401


def test_rate_limit_is_per_person_and_only_after_a_successful_check(keys, monkeypatch):
    ks, ka, kb = keys
    monkeypatch.setattr(server, "RATE_LIMIT_PER_MIN", 3)
    c = client(ks)
    codes = [c.get("/mcp", headers={"x-api-key": ka}).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    assert c.get("/mcp", headers={"x-api-key": ka}).headers.get("retry-after")
    assert c.get("/mcp", headers={"x-api-key": kb}).status_code == 200  # another person is not affected


def test_failed_attempts_never_lock_out_valid_keys(keys, monkeypatch):
    ks, ka, _ = keys
    monkeypatch.setattr(server, "FAILED_AUTH_PER_MINUTE", 3)
    c = client(ks)
    bad = [c.get("/mcp", headers={"x-api-key": "bad"}).status_code for _ in range(5)]
    assert bad[:2] == [401, 401] and bad[-1] == 429  # cosmetic 429 during a flood
    assert c.get("/mcp", headers={"x-api-key": ka}).status_code == 200  # valid key still passes


def test_public_pages_are_rate_limited_per_client(keys, monkeypatch):
    ks, _, _ = keys
    monkeypatch.setattr(server, "PUBLIC_RATE_LIMIT_PER_MIN", 2)
    c = client(ks)
    assert [c.get("/status").status_code for _ in range(3)] == [200, 200, 429]
    assert c.get("/health").status_code == 200  # liveness is never limited


def test_call_log_has_user_tool_and_key_id_but_never_arguments(keys, caplog):
    ks, ka, _ = keys
    c = client(ks)
    msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
           "params": {"name": "search_documents", "arguments": {"query": "TOP-SECRET-QUERY-TEXT"}}}
    with caplog.at_level(logging.INFO, logger="porygon.calls"):
        r = c.post("/mcp", content=json.dumps(msg), headers={"x-api-key": ka})
    assert r.status_code == 200 and r.text == "inner:" + str(len(json.dumps(msg)))  # body is replayed intact
    text = "\n".join(caplog.messages)
    assert "user=anna" in text and "tool=search_documents" in text and "key_id=" in text
    assert "TOP-SECRET-QUERY-TEXT" not in text and ka not in text


def test_oversized_request_is_refused(keys, monkeypatch):
    ks, ka, _ = keys
    monkeypatch.setattr(server, "MAX_BODY_BYTES", 100)
    c = client(ks)
    assert c.post("/mcp", content=b"x" * 500, headers={"x-api-key": ka}).status_code == 413


def test_status_endpoint_reports_stale_then_ok(tmp_path, monkeypatch):
    db = str(tmp_path / "s.db")
    monkeypatch.setattr(store, "connect_ro", lambda: _ro(db))
    con = store.connect_rw(db)
    import time

    con.execute("INSERT INTO runs VALUES ('a', 1, ?, 1, 5, 0, 0, 0, '')", (time.time() - 30 * 86400,))
    con.commit()
    ks = auth.KeyStore(tmp_path / "k.json", legacy_key="k")
    c = TestClient(server.ApiKeyMiddleware(server.mcp.streamable_http_app(), ks))
    r = c.get("/status")
    assert (r.status_code, r.text) == (503, "stale")
    con.execute("INSERT INTO runs VALUES ('a', 1, ?, 1, 5, 0, 0, 0, '')", (time.time(),))
    con.commit()
    r = c.get("/status")
    assert (r.status_code, r.text) == (200, "ok")
    assert r.headers["cache-control"] == "no-store"


def _ro(path):
    import sqlite3

    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def test_build_app_needs_a_key(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "KEYS_FILE", str(tmp_path / "none.json"))
    monkeypatch.setattr(server, "API_KEY", "")
    with pytest.raises(SystemExit):
        server.build_app()
    monkeypatch.setattr(server, "API_KEY", "legacy-key")
    assert server.build_app() is not None


def test_build_app_refuses_a_broken_key_file(monkeypatch, tmp_path):
    bad = tmp_path / "keys.json"
    bad.write_text("garbage")
    monkeypatch.setattr(server, "KEYS_FILE", str(bad))
    with pytest.raises(SystemExit):
        server.build_app()
