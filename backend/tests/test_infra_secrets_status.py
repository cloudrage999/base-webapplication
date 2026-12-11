"""Configuration tab -> Infrastructure secrets: status only, never a value; weak/common values are flagged."""
import os, sys, asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
import httpx


def _get(env):
    import main
    from deps import require_admin
    main.app.dependency_overrides[require_admin] = lambda: {"user_id": 1, "username": "admin", "role": "admin"}
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        async def go():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://t") as c:
                return (await c.get("/api/admin/secrets-status")).json()
        return asyncio.new_event_loop().run_until_complete(go())
    finally:
        main.app.dependency_overrides.pop(require_admin, None)
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def test_values_never_returned_and_weak_flagged():
    strong = "q7Zr-91xKd_Lm40vTs83wPb25nYc66"
    d = _get({"REDIS_PASSWORD": "changeme", "GRAFANA_ADMIN_PASSWORD": strong, "BACKUP_PASSPHRASE": "Summer2026!Summer2026!"})
    by = {s["name"]: s for s in d["secrets"]}
    assert by["REDIS_PASSWORD"]["weak"] and by["BACKUP_PASSPHRASE"]["weak"]
    assert by["GRAFANA_ADMIN_PASSWORD"]["visible"] and not by["GRAFANA_ADMIN_PASSWORD"]["weak"] and len(by["GRAFANA_ADMIN_PASSWORD"]["fingerprint"]) == 8
    blob = str(d)
    assert strong not in blob and "changeme" not in blob.replace("'changeme'", "")
