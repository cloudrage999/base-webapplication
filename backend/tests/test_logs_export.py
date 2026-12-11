"""Logs tab: text search and CSV export.

The export must apply the same server-side restrictions as the list (a non-admin sees only their own visible events and
never IP addresses), and a username or detail that starts like a spreadsheet formula must not run as one in Excel."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

import audit_log
from routers import admin


def _client(role, captured):
    async def fake_query(**kw):
        captured.update(kw)
        return {"entries": [
            {"created_at": "2026-11-30T10:00:00", "severity": "info", "event_type": "login_success",
             "username": "=HYPERLINK(\"http://x\")", "user_id": 7, "detail": "+cmd|calc", "ip_address": "10.0.0.9"},
        ], "limit": kw["limit"], "offset": 0}

    app = FastAPI()
    app.include_router(admin.router)
    app.dependency_overrides[admin.get_current_user] = lambda: {"user_id": 7, "role": role, "username": "u"}
    return app, fake_query


def test_csv_cell_neutralises_formulas():
    assert admin._csv_cell("=1+1") == "'=1+1"
    assert admin._csv_cell("@SUM(A1)") == "'@SUM(A1)"
    assert admin._csv_cell("-2") == "'-2"
    assert admin._csv_cell("normal text") == "normal text"
    assert admin._csv_cell(None) == ""


def test_admin_export_has_ip_and_filters(monkeypatch):
    seen = {}
    app, fake = _client("admin", seen)
    monkeypatch.setattr(audit_log, "query_audit_log", fake)
    r = TestClient(app).get("/api/logs/export?q=alice&severity=warning&event_type=login_failed&user_id=3")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    lines = r.content.decode("utf-8-sig").splitlines()
    assert lines[0].endswith(",ip_address")
    assert "'=HYPERLINK" in lines[1] and "'+cmd|calc" in lines[1]
    assert seen["text"] == "alice" and seen["event_type"] == "login_failed" and seen["filter_user_id"] == 3
    assert seen["is_admin"] is True and seen["limit"] == admin._CSV_EXPORT_MAX


def test_user_export_is_restricted(monkeypatch):
    seen = {}
    app, fake = _client("user", seen)
    monkeypatch.setattr(audit_log, "query_audit_log", fake)
    r = TestClient(app).get("/api/logs/export?user_id=1&event_type=user_created")
    assert r.status_code == 200
    header = r.content.decode("utf-8-sig").splitlines()[0]
    assert "ip_address" not in header
    # another user's id and an admin-only event type are ignored, not obeyed
    assert seen["is_admin"] is False and seen["filter_user_id"] is None and seen["event_type"] is None
    assert seen["requesting_user_id"] == 7


def test_list_passes_search_and_range(monkeypatch):
    seen = {}
    app, fake = _client("admin", seen)
    monkeypatch.setattr(audit_log, "query_audit_log", fake)
    r = TestClient(app).get("/api/logs?q=bob&since=2026-11-01T00:00:00&until=2026-11-02T00:00:00")
    assert r.status_code == 200
    assert seen["text"] == "bob" and seen["since"].day == 1 and seen["until"].day == 2
    assert TestClient(app).get("/api/logs?since=yesterday").status_code == 422
