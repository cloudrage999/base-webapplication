import asyncio, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")

from scenarios.runner import Service


class _Store:
    def __init__(self):
        self.saved = None

    async def update_run(self, rid, **kw):
        self.saved = kw


def test_run_db_store_keeps_checked_values_and_separates_failed_lookups():
    # check_one always carries an "error" key (None unless that query failed): such rows are results, not errors
    acc = [{"table": "T", "column": "C", "result": "pass", "error": None, "after_order": 2},
           {"table": "T", "column": "D", "result": "fail", "error": None, "after_order": None},
           {"after_order": 3, "error": "database check failed: down"}]
    svc = Service.__new__(Service)
    svc.store = _Store()
    asyncio.run(Service._db_store(svc, {"id": "r1", "manual": None}, acc))
    d = svc.store.saved["manual"]["db_check"]
    assert [r["result"] for r in d["results"]] == ["pass", "fail"]
    assert d["error"] == "database check failed: down" and d["ok"] is False
    svc.store.saved = None
    asyncio.run(Service._db_store(svc, {"id": "r1", "manual": None}, acc[:1]))
    assert svc.store.saved["manual"]["db_check"]["ok"] is True
