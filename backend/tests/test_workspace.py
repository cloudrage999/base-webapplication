"""Team Workspace: permission matrix, mentions -> notifications, sharing visibility, audit rows, input limits.
In-process HTTP (httpx ASGI transport) on a real Postgres."""
import asyncio, os, sys, itertools
import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")

import httpx
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from pg_helper import TempPg
from auth import get_current_user
from workspace import api as ws_api
from workspace.store import Store
from scenarios.store import Store as ScnStore

_pg = TempPg()
pytestmark = pytest.mark.skipif(not _pg.url, reason="no PostgreSQL available")
_n = itertools.count(1)


import atexit
atexit.register(_pg.stop)   # shared with test_workspace_library_chat.py, so it must outlive this module


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


USERS = {"root": (1, "admin"), "ann": (2, "user"), "bob": (3, "user"), "cat": (4, "user"), "dan": (5, "user"),
         "eve": (6, "user"), "out": (7, "user"), "zed": (8, "user"), "kim": (9, "user")}
ROLE_OF = {"ann": "Admin", "bob": "Maintainer", "cat": "Tester", "dan": "Analyst", "eve": "Viewer"}


class Env:
    def __init__(self, eng, store):
        self.eng, self.store = eng, store
        self._c = {}

    def c(self, name):
        if name not in self._c:
            uid, role = USERS[name]
            app = FastAPI()
            app.include_router(ws_api.router)
            app.dependency_overrides[get_current_user] = lambda: {"user_id": uid, "username": name, "role": role}
            self._c[name] = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        return self._c[name]

    async def sql(self, q, **p):
        async with self.eng.begin() as c:
            r = await c.execute(text(q), p)
            return r.all() if r.returns_rows else []

    async def group(self, name=None, members=ROLE_OF):
        """A group created by the platform admin with the 5 role holders."""
        name = name or f"g{next(_n)}"
        r = await self.c("root").post("/api/workspace/groups", json={"name": name, "members": [{"username": u, "role": r} for u, r in members.items()]})
        assert r.status_code == 201, r.text
        return r.json()["id"]


async def env():
    eng = create_async_engine(_pg.url, poolclass=NullPool)
    async with eng.begin() as c:
        await c.execute(text("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username VARCHAR(50) UNIQUE NOT NULL, role VARCHAR(20) DEFAULT 'user', is_active BOOLEAN DEFAULT TRUE)"))
        for n, (i, r) in USERS.items():
            await c.execute(text("INSERT INTO users (id, username, role) VALUES (:i, :n, :r) ON CONFLICT DO NOTHING"), dict(i=i, n=n, r=r))
        await c.execute(text("CREATE TABLE IF NOT EXISTS hub_configs (id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL, hub_name VARCHAR(100))"))
    await ScnStore(eng).ensure_schema()
    st = Store(eng)
    await st.ensure_schema()
    await st.ensure_schema()          # idempotent bootstrap
    ws_api.init(st)
    return Env(eng, st)


P = "/api/workspace"
ORDER_SHARE = {"item_type": "orders_file", "item_ref": "file-1", "title": "morning orders.txt"}


# ------------------------------------------------------------------------------------------------ permission matrix
def test_permission_matrix():
    async def go():
        e = await env()
        g = await e.group()
        who = ["eve", "dan", "cat", "bob", "ann"]          # Viewer .. Admin
        counter = itertools.count(1)
        # action -> (minimum role, request factory(client, user) -> response)
        acts = {
            "read": ("Viewer", lambda c, u: c.get(f"{P}/groups/{g}")),
            "thread": ("Analyst", lambda c, u: c.post(f"{P}/groups/{g}/threads", json={"title": "t", "body": "hi"})),
            "task": ("Admin", lambda c, u: c.post(f"{P}/groups/{g}/tasks", json={"title": "t"})),
            "share": ("Tester", lambda c, u: c.post(f"{P}/groups/{g}/shares", json={**ORDER_SHARE, "item_ref": f"f{next(counter)}"})),
            "audit": ("Admin", lambda c, u: c.get(f"{P}/groups/{g}/audit")),
            "add_member": ("Admin", lambda c, u: c.post(f"{P}/groups/{g}/members", json={"username": "zed", "role": "Viewer"}) if next(counter) % 2 else c.patch(f"{P}/groups/{g}", json={"description": "x"})),
        }
        names = list(ROLE_OF)[::-1]
        for act, (need, fn) in acts.items():
            if act == "add_member":
                continue
            for u in who:
                r = await fn(e.c(u), u)
                allowed = ["Viewer", "Analyst", "Tester", "Maintainer", "Admin"].index(ROLE_OF[u]) >= ["Viewer", "Analyst", "Tester", "Maintainer", "Admin"].index(need)
                assert (r.status_code < 300) == allowed, (act, u, r.status_code, r.text)
                if not allowed:
                    assert r.status_code == 403
        # group admin controls: only Admin (and platform admin)
        for u in ("eve", "dan", "cat", "bob"):
            assert (await e.c(u).post(f"{P}/groups/{g}/members", json={"username": "zed", "role": "Viewer"})).status_code == 403
            assert (await e.c(u).patch(f"{P}/groups/{g}", json={"description": "x"})).status_code == 403
            assert (await e.c(u).delete(f"{P}/groups/{g}")).status_code == 403
            assert (await e.c(u).patch(f"{P}/groups/{g}/members/{USERS['eve'][0]}", json={"role": "Admin"})).status_code == 403
        assert (await e.c("ann").post(f"{P}/groups/{g}/members", json={"username": "zed", "role": "Viewer"})).status_code == 201
        assert (await e.c("ann").patch(f"{P}/groups/{g}/members/{USERS['zed'][0]}", json={"role": "Analyst"})).status_code == 200
        # any user may create a group (Telegram style); they become its Admin
        mine = await e.c("ann").post(f"{P}/groups", json={"name": "anns own"})
        assert mine.status_code == 201 and mine.json()["my_role"] == "Admin"
        # outsiders: the group does not exist for them, for any verb
        for r in (await e.c("out").get(f"{P}/groups/{g}"), await e.c("out").get(f"{P}/groups/{g}/audit"),
                  await e.c("out").post(f"{P}/groups/{g}/tasks", json={"title": "t"}), await e.c("out").post(f"{P}/groups/{g}/threads", json={"title": "t"}),
                  await e.c("out").get(f"{P}/tasks", params={"group_id": g}), await e.c("out").get(f"{P}/activity", params={"group_id": g})):
            assert r.status_code == 404, r.text
        assert all(x["id"] != g for x in (await e.c("out").get(f"{P}/groups")).json()["items"])
        assert any(x["id"] == g for x in (await e.c("root").get(f"{P}/groups")).json()["items"])     # platform admin sees every group
        assert (await e.c("root").post(f"{P}/groups/{g}/tasks", json={"title": "by platform admin"})).status_code == 201
        assert (await e.c("out").get(f"{P}/audit")).status_code == 403
        assert (await e.c("root").get(f"{P}/audit")).status_code == 200

        # content rules: creator / assignee / Maintainer
        dan, eve, bob, cat = (USERS[n][0] for n in ("dan", "eve", "bob", "cat"))
        t = (await e.c("ann").post(f"{P}/groups/{g}/tasks", json={"title": "mine", "assignee_id": cat})).json()
        assert (await e.c("eve").patch(f"{P}/tasks/{t['id']}", json={"status": "done"})).status_code == 403          # Viewer
        assert (await e.c("cat").patch(f"{P}/tasks/{t['id']}", json={"status": "doing"})).status_code == 200         # assignee (Tester)
        t2 = (await e.c("ann").post(f"{P}/groups/{g}/tasks", json={"title": "other"})).json()
        assert (await e.c("dan").patch(f"{P}/tasks/{t2['id']}", json={"status": "done"})).status_code == 403         # unrelated Analyst
        assert (await e.c("bob").patch(f"{P}/tasks/{t2['id']}", json={"status": "done"})).status_code == 403         # Maintainer: not an Admin
        assert (await e.c("cat").patch(f"{P}/tasks/{t['id']}", json={"status": "done"})).status_code == 403          # assignee may not self-complete
        assert (await e.c("cat").patch(f"{P}/tasks/{t['id']}", json={"title": "renamed"})).status_code == 403         # nor edit it
        assert (await e.c("ann").patch(f"{P}/tasks/{t2['id']}", json={"status": "done"})).status_code == 200         # Admin
        assert (await e.c("dan").delete(f"{P}/tasks/{t2['id']}")).status_code == 403
        assert (await e.c("bob").delete(f"{P}/tasks/{t2['id']}")).status_code == 403
        assert (await e.c("ann").delete(f"{P}/tasks/{t2['id']}")).status_code == 200
        # shares: Tester can change/remove own, not others'; Maintainer anything
        s1 = (await e.c("cat").post(f"{P}/groups/{g}/shares", json={**ORDER_SHARE, "item_ref": "own"})).json()
        s2 = (await e.c("bob").post(f"{P}/groups/{g}/shares", json={**ORDER_SHARE, "item_ref": "bobs"})).json()
        assert (await e.c("cat").patch(f"{P}/shares/{s1['id']}", json={"permission": "edit"})).json()["permission"] == "edit"
        assert (await e.c("cat").delete(f"{P}/shares/{s2['id']}")).status_code == 403
        assert (await e.c("eve").delete(f"{P}/shares/{s1['id']}")).status_code == 403
        assert (await e.c("bob").delete(f"{P}/shares/{s1['id']}")).status_code == 200
        # threads: author resolves own, other Analyst cannot, Maintainer can; deleting comments
        th = (await e.c("dan").post(f"{P}/groups/{g}/threads", json={"title": "x", "body": "c1"})).json()
        assert (await e.c("eve").post(f"{P}/threads/{th['id']}/resolve")).status_code == 403
        assert (await e.c("cat").post(f"{P}/threads/{th['id']}/resolve")).status_code == 403
        assert (await e.c("dan").post(f"{P}/threads/{th['id']}/resolve")).json()["status"] == "resolved"
        assert (await e.c("dan").post(f"{P}/threads/{th['id']}/resolve")).status_code == 409
        assert (await e.c("bob").post(f"{P}/threads/{th['id']}/reopen")).json()["status"] == "open"
        cm = (await e.c("cat").post(f"{P}/threads/{th['id']}/comments", json={"body": "mine"})).json()
        assert (await e.c("dan").delete(f"{P}/comments/{cm['id']}")).status_code == 403
        assert (await e.c("bob").delete(f"{P}/comments/{cm['id']}")).status_code == 200
        # the last Admin cannot be demoted; leaving hands the group to another member (checked at the end of this block)
        assert (await e.c("ann").delete(f"{P}/groups/{g}/members/{USERS['root'][0]}")).status_code == 200
        assert (await e.c("ann").patch(f"{P}/groups/{g}/members/{USERS['ann'][0]}", json={"role": "Viewer"})).status_code == 409
        # any member may leave; their open tasks are unassigned
        assert (await e.c("cat").delete(f"{P}/groups/{g}/members/{cat}")).status_code == 200
        assert (await e.c("cat").get(f"{P}/groups/{g}")).status_code == 404
        assert (await e.c("dan").get(f"{P}/tasks/{t['id']}")).json()["assignee_id"] is None
    run(go())


# ------------------------------------------------------------------------------------------------ mentions & notifications
def test_mentions_and_notifications():
    async def go():
        e = await env()
        await e.sql("DELETE FROM ws_notifications")      # users are shared by all tests
        g = await e.group(members={**ROLE_OF})
        ids = {n: USERS[n][0] for n in USERS}

        async def notes(u, **q):
            return (await e.c(u).get(f"{P}/notifications", params=q)).json()
        # thread by dan mentioning bob, eve (Viewer, still notified), out (not a member: ignored), dan himself (no self-notification)
        th = (await e.c("dan").post(f"{P}/groups/{g}/threads", json={"title": "latency spike", "target_type": "time_range", "target_ref": "run-1", "t_from_s": 1.5, "t_to_s": 9, "body": "@bob and @EVE please look, cc @out @dan @nobody"})).json()
        assert th["t_from_s"] == 1.5 and th["target_ref"] == "run-1"
        nb, ne = await notes("bob"), await notes("eve")
        assert [n["kind"] for n in nb["items"]] == ["mention"] and nb["unread"] == 1 and ne["unread"] == 1
        assert nb["items"][0]["actor_name"] == "dan" and nb["items"][0]["ref_id"] == th["id"]
        assert (await notes("out"))["total"] == 0 and (await notes("dan"))["total"] == 0
        # a comment by cat: thread owner dan gets a "comment" notification; mentioned bob only gets the mention
        c1 = (await e.c("cat").post(f"{P}/threads/{th['id']}/comments", json={"body": "looking, @bob @dan"})).json()
        assert [m["username"] for m in c1["mentions"]] == ["bob", "dan"]
        assert sorted(n["kind"] for n in (await notes("dan"))["items"]) == ["mention"]            # mentioned AND owner -> one notification, not two
        assert (await notes("bob"))["unread"] == 2
        c2 = (await e.c("cat").post(f"{P}/threads/{th['id']}/comments", json={"body": "plain comment"})).json()
        assert [n["kind"] for n in (await notes("dan"))["items"]] == ["comment", "mention"]
        assert (await notes("cat"))["total"] == 0
        # reply with parent_id; a foreign parent is refused
        assert (await e.c("bob").post(f"{P}/threads/{th['id']}/comments", json={"body": "ack", "parent_id": c1["id"]})).json()["parent_id"] == c1["id"]
        th2 = (await e.c("dan").post(f"{P}/groups/{g}/threads", json={"title": "other"})).json()
        assert (await e.c("bob").post(f"{P}/threads/{th2['id']}/comments", json={"body": "x", "parent_id": c1["id"]})).status_code == 400
        # unread count + mark read (only your own)
        assert (await e.c("bob").get(f"{P}/notifications/unread-count")).json() == {"unread": 2}
        first = (await notes("bob"))["items"][-1]["id"]
        assert (await e.c("eve").post(f"{P}/notifications/read", json={"ids": [first]})).json()["marked"] == 0
        assert (await e.c("bob").post(f"{P}/notifications/read", json={"ids": [first]})).json() == {"marked": 1, "unread": 1}
        assert (await notes("bob", unread_only=True))["total"] == 1
        assert (await e.c("bob").post(f"{P}/notifications/read", json={"all": True})).json()["unread"] == 0
        assert (await e.c("bob").post(f"{P}/notifications/read", json={})).status_code == 400
        # assignment (not to yourself), task comments notify creator + assignee, resolve notifies author
        before = (await notes("cat"))["total"]
        t = (await e.c("ann").post(f"{P}/groups/{g}/tasks", json={"title": "fix it", "assignee_id": ids["cat"]})).json()
        self_t = (await e.c("ann").post(f"{P}/groups/{g}/tasks", json={"title": "mine", "assignee_id": ids["ann"]})).json()
        n = await notes("cat")
        assert n["total"] == before + 1 and n["items"][0]["kind"] == "assignment" and n["items"][0]["ref_type"] == "task"
        assert all(x["kind"] != "assignment" for x in (await notes("ann"))["items"])
        await e.c("cat").post(f"{P}/tasks/{t['id']}/comments", json={"body": "on it"})
        assert (await notes("ann"))["items"][0]["kind"] == "comment"
        await e.c("bob").post(f"{P}/tasks/{t['id']}/comments", json={"body": "@cat check"})
        assert [x["kind"] for x in (await notes("cat"))["items"][:2]] == ["mention", "assignment"]   # mention replaces the assignee comment note
        assert (await e.c("ann").patch(f"{P}/tasks/{t['id']}", json={"assignee_id": ids["bob"]})).status_code == 200
        assert (await notes("bob"))["items"][0]["kind"] == "assignment"
        # demand 4 (2026-11): an Admin may assign anyone; a user outside the group joins it as an Analyst and is notified
        assert (await e.c("ann").patch(f"{P}/tasks/{t['id']}", json={"assignee_id": USERS["kim"][0]})).status_code == 200
        assert [x["kind"] for x in (await notes("kim"))["items"][:2]] == ["assignment", "membership"]
        assert (await e.c("kim").get(f"{P}/groups/{g}")).status_code == 200
        assert (await e.c("ann").patch(f"{P}/tasks/{t['id']}", json={"assignee_id": 999999})).status_code == 400   # no such user
        await e.c("bob").post(f"{P}/threads/{th['id']}/resolve")
        assert "resolved" in (await notes("dan"))["items"][0]["text"]
        # sharing notifies the other members, not the sharer
        await e.c("cat").post(f"{P}/groups/{g}/shares", json={**ORDER_SHARE, "item_ref": "n1"})
        assert (await notes("eve"))["items"][0]["kind"] == "share" and (await notes("cat"))["items"][0]["kind"] != "share"
        # a user removed from the group no longer receives notifications for it
        await e.c("ann").delete(f"{P}/groups/{g}/members/{ids['eve']}")
        top = (await notes("eve"))["items"][0]["id"]
        await e.c("dan").post(f"{P}/threads/{th2['id']}/comments", json={"body": "@eve ping"})
        assert (await notes("eve"))["items"][0]["id"] == top
        # unread badge only counts the caller's rows
        assert (await e.c("out").get(f"{P}/notifications/unread-count")).json() == {"unread": 0}
    run(go())


# ------------------------------------------------------------------------------------------------ sharing visibility
def test_sharing_visibility_and_no_secrets():
    async def go():
        e = await env()
        g1 = await e.group()
        g2 = await e.group(members={"dan": "Analyst", "ann": "Admin"})
        # ownership: scenario / run / comparison / config are checked against the owning user
        await e.sql("INSERT INTO scn_scenarios (id, owner_id, name) VALUES (9001, :o, 'sc-9001') ON CONFLICT DO NOTHING", o=USERS["cat"][0])
        await e.sql("INSERT INTO scn_runs (id, scenario_id, version, user_id) VALUES ('run-a', 9001, 1, :o), ('run-b', 9001, 1, :o) ON CONFLICT DO NOTHING", o=USERS["cat"][0])
        await e.sql("INSERT INTO hub_configs (id, user_id, hub_name) VALUES (9001, :o, 'h') ON CONFLICT DO NOTHING", o=USERS["cat"][0])
        sc = {"item_type": "scenario", "item_ref": "9001", "title": "Order flow", "permission": "comment"}
        assert (await e.c("bob").post(f"{P}/groups/{g1}/shares", json=sc)).status_code == 403          # Maintainer, but not the owner
        r = await e.c("cat").post(f"{P}/groups/{g1}/shares", json=sc)
        assert r.status_code == 201 and r.json()["permission"] == "comment"
        assert (await e.c("cat").post(f"{P}/groups/{g1}/shares", json=sc)).status_code == 409          # already shared
        assert (await e.c("cat").post(f"{P}/groups/{g1}/shares", json={**sc, "item_ref": "424242"})).status_code == 404
        assert (await e.c("cat").post(f"{P}/groups/{g1}/shares", json={"item_type": "run", "item_ref": "run-a", "title": "run A", "permission": "view"})).status_code == 201
        assert (await e.c("cat").post(f"{P}/groups/{g1}/shares", json={"item_type": "comparison", "item_ref": "run-a,run-b", "title": "A vs B", "permission": "view"})).status_code == 201
        assert (await e.c("cat").post(f"{P}/groups/{g1}/shares", json={"item_type": "comparison", "item_ref": "run-a", "title": "x"})).status_code == 400
        assert (await e.c("bob").post(f"{P}/groups/{g1}/shares", json={"item_type": "config", "item_ref": "9001", "title": "hub cfg"})).status_code == 403
        assert (await e.c("cat").post(f"{P}/groups/{g1}/shares", json={"item_type": "config", "item_ref": "9001", "title": "hub cfg", "permission": "view"})).status_code == 201
        assert (await e.c("root").post(f"{P}/groups/{g1}/shares", json={"item_type": "scenario", "item_ref": "9001", "title": "again"})).status_code == 409
        # only a snapshot of type/ref/title/permission is ever stored: secrets in the body are refused, not kept
        for extra in ({"password": "hunter2"}, {"credentials": {"u": "x"}}, {"content": "all my orders"}):
            assert (await e.c("cat").post(f"{P}/groups/{g1}/shares", json={**ORDER_SHARE, "item_ref": "z", **extra})).status_code == 422
        rows = (await e.c("eve").get(f"{P}/shares", params={"group_id": g1})).json()
        assert rows["total"] == 4
        allowed = {"id", "group_id", "item_type", "item_ref", "title", "permission", "shared_by", "shared_by_name", "created_at", "updated_at", "group_name"}
        assert all(set(x) == allowed for x in rows["items"])
        cols = {r[0] for r in await e.sql("SELECT column_name FROM information_schema.columns WHERE table_name = 'ws_shares'")}
        assert not any(k in c for c in cols for k in ("secret", "password", "credential", "token", "content", "data"))
        # visibility: members see their groups' shares only
        assert (await e.c("out").get(f"{P}/shares")).json()["total"] == 0
        assert (await e.c("out").get(f"{P}/shares", params={"group_id": g1})).status_code == 404
        await e.c("ann").post(f"{P}/groups/{g2}/shares", json={**ORDER_SHARE, "item_ref": "g2only", "title": "g2 file"})
        dan_all = (await e.c("dan").get(f"{P}/shares", params={"limit": 200})).json()
        assert {g1, g2} <= {x["group_id"] for x in dan_all["items"]}
        eve_all = (await e.c("eve").get(f"{P}/shares", params={"limit": 200})).json()      # eve is in g1 but not g2
        assert g1 in {x["group_id"] for x in eve_all["items"]} and g2 not in {x["group_id"] for x in eve_all["items"]}
        assert (await e.c("eve").get(f"{P}/shares", params={"group_id": g2})).status_code == 404
        assert [x["item_type"] for x in (await e.c("eve").get(f"{P}/shares", params={"item_type": "run"})).json()["items"]] == ["run"]
        # unsharing removes it from view
        sid = rows["items"][0]["id"]
        assert (await e.c("cat").delete(f"{P}/shares/{sid}")).status_code == 200
        assert (await e.c("eve").get(f"{P}/shares", params={"group_id": g1})).json()["total"] == 3
        # activity feed is group-scoped too
        assert g2 not in {a["group_id"] for a in (await e.c("eve").get(f"{P}/activity", params={"limit": 200})).json()["items"]}
        assert any("shared" in a["summary"] for a in (await e.c("eve").get(f"{P}/activity", params={"group_id": g1})).json()["items"])
    run(go())


# ------------------------------------------------------------------------------------------------ audit
def test_audit_rows_and_immutability():
    async def go():
        e = await env()
        g = await e.group()
        ann, dan = USERS["ann"][0], USERS["dan"][0]
        th = (await e.c("dan").post(f"{P}/groups/{g}/threads", json={"title": "a", "body": "hello @bob"})).json()
        await e.c("dan").post(f"{P}/threads/{th['id']}/resolve")
        await e.c("dan").post(f"{P}/threads/{th['id']}/reopen")
        t = (await e.c("ann").post(f"{P}/groups/{g}/tasks", json={"title": "t", "assignee_id": USERS["cat"][0], "evidence": [{"type": "time_range", "ref": "run-1", "t_from_s": 0, "t_to_s": 5}]})).json()
        await e.c("ann").patch(f"{P}/tasks/{t['id']}", json={"status": "doing", "priority": "urgent"})
        sh = (await e.c("cat").post(f"{P}/groups/{g}/shares", json=ORDER_SHARE)).json()
        await e.c("cat").patch(f"{P}/shares/{sh['id']}", json={"permission": "edit"})
        await e.c("ann").patch(f"{P}/groups/{g}", json={"description": "new"})
        await e.c("ann").post(f"{P}/groups/{g}/members", json={"username": "zed", "role": "Viewer"})
        await e.c("ann").patch(f"{P}/groups/{g}/members/{USERS['zed'][0]}", json={"role": "Tester"})
        await e.c("ann").delete(f"{P}/groups/{g}/members/{USERS['zed'][0]}")
        await e.c("cat").delete(f"{P}/shares/{sh['id']}")
        await e.c("ann").delete(f"{P}/tasks/{t['id']}")
        # refused attempts leave no row
        n_before = len(await e.sql("SELECT 1 FROM ws_audit WHERE group_id = :g", g=g))
        assert (await e.c("eve").post(f"{P}/groups/{g}/tasks", json={"title": "no"})).status_code == 403
        assert (await e.c("eve").post(f"{P}/groups/{g}/tasks", json={"title": ""})).status_code == 422
        assert len(await e.sql("SELECT 1 FROM ws_audit WHERE group_id = :g", g=g)) == n_before

        rows = (await e.c("ann").get(f"{P}/groups/{g}/audit", params={"limit": 200})).json()["items"]
        actions = [r["action"] for r in rows][::-1]
        assert actions == ["group.create", "thread.create", "comment.create", "thread.resolved", "thread.reopen", "task.create", "task.update", "share.create",
                           "share.update", "group.update", "member.add", "member.role", "member.remove", "share.delete", "task.delete"]
        by = {r["action"]: r for r in rows}
        assert by["thread.create"]["actor_name"] == "dan" and by["thread.create"]["actor_id"] == dan and by["thread.create"]["at"]
        assert by["comment.create"]["detail"]["mentions"] == ["bob"] and "hello" not in str(by["comment.create"]["detail"])    # no bodies in the log
        assert by["task.update"]["detail"]["status"] == {"from": "todo", "to": "doing"}
        assert by["member.role"]["detail"] == {"username": "zed", "from": "Viewer", "to": "Tester"}
        assert by["group.create"]["actor_name"] == "root" and by["share.update"]["actor_name"] == "cat"
        # filter by prefix; platform audit sees everything; non-admins see nothing
        assert {r["action"].split(".")[0] for r in (await e.c("ann").get(f"{P}/groups/{g}/audit", params={"action": "member"})).json()["items"]} == {"member"}
        assert (await e.c("bob").get(f"{P}/groups/{g}/audit")).status_code == 403
        # immutable at the database: UPDATE / DELETE / TRUNCATE are refused
        for q in ("UPDATE ws_audit SET actor_name = 'x'", "DELETE FROM ws_audit", "TRUNCATE ws_audit"):
            with pytest.raises(Exception, match="append-only"):
                await e.sql(q)
        # deleting the group keeps its audit trail
        total = len(await e.sql("SELECT 1 FROM ws_audit WHERE group_id = :g", g=g))
        assert (await e.c("ann").delete(f"{P}/groups/{g}")).status_code == 200
        assert len(await e.sql("SELECT 1 FROM ws_audit WHERE group_id = :g", g=g)) == total + 1
        assert (await e.c("root").get(f"{P}/audit", params={"limit": 1})).json()["items"][0]["action"] == "group.delete"
        assert (await e.c("ann").get(f"{P}/groups/{g}")).status_code == 404
        assert (await e.sql("SELECT 1 FROM ws_tasks WHERE group_id = :g", g=g)) == []
    run(go())


# ------------------------------------------------------------------------------------------------ limits & validation
def test_input_limits_and_validation():
    async def go():
        e = await env()
        g = await e.group()
        ann, dan = e.c("ann"), e.c("dan")
        bad = [
            (ann.post(f"{P}/groups/{g}/tasks", json={"title": "x" * 201})),
            (ann.post(f"{P}/groups/{g}/tasks", json={"title": "x", "description": "d" * 5001})),
            (ann.post(f"{P}/groups/{g}/tasks", json={"title": "x", "priority": "critical"})),
            (ann.post(f"{P}/groups/{g}/tasks", json={"title": "x", "status": "waiting"})),
            (ann.post(f"{P}/groups/{g}/tasks", json={"title": "x", "due_date": "tomorrow"})),
            (ann.post(f"{P}/groups/{g}/tasks", json={"title": "x", "unknown": 1})),
            (ann.post(f"{P}/groups/{g}/tasks", json={"title": "x", "evidence": [{"type": "run", "ref": "r"}] * 11})),
            (ann.post(f"{P}/groups/{g}/tasks", json={"title": "x", "evidence": [{"type": "time_range", "ref": "r", "t_from_s": 9, "t_to_s": 1}]})),
            (ann.post(f"{P}/groups/{g}/tasks", json={"title": "x", "evidence": [{"type": "time_range", "ref": "r"}]})),
            (ann.post(f"{P}/groups/{g}/tasks", json={"title": "x", "evidence": [{"type": "run", "ref": "bad ref!"}]})),
            (ann.post(f"{P}/groups/{g}/tasks", json={"title": "x", "evidence": [{"type": "run", "ref": "r", "t_from_s": 1, "t_to_s": 2}]})),
            (dan.post(f"{P}/groups/{g}/threads", json={"title": "x" * 201})),
            (dan.post(f"{P}/groups/{g}/threads", json={"title": "x", "body": "b" * 4001})),
            (dan.post(f"{P}/groups/{g}/threads", json={"title": "x", "target_type": "run"})),                       # needs a ref
            (dan.post(f"{P}/groups/{g}/threads", json={"title": "x", "target_type": "time_range", "target_ref": "r", "t_from_s": 5, "t_to_s": 1})),
            (dan.post(f"{P}/groups/{g}/threads", json={"title": "x", "target_type": "time_range", "target_ref": "r", "t_from_s": -1, "t_to_s": 1})),
            (dan.post(f"{P}/groups/{g}/threads", json={"title": "x", "target_type": "time_range", "target_ref": "r", "t_from_s": 0, "t_to_s": 1e12})),
            (dan.post(f"{P}/groups/{g}/threads", json={"title": "x", "target_type": "generic", "t_from_s": 1, "t_to_s": 2})),
            (dan.post(f"{P}/groups/{g}/threads", json={"title": "x", "target_type": "galaxy"})),
            (dan.post(f"{P}/groups/{g}/shares", json={**ORDER_SHARE, "title": "t" * 201})),
            (e.c("cat").post(f"{P}/groups/{g}/shares", json={**ORDER_SHARE, "title": "t" * 201})),
            (e.c("cat").post(f"{P}/groups/{g}/shares", json={**ORDER_SHARE, "item_type": "password_vault"})),
            (e.c("cat").post(f"{P}/groups/{g}/shares", json={**ORDER_SHARE, "permission": "owner"})),
            (e.c("cat").post(f"{P}/groups/{g}/shares", json={**ORDER_SHARE, "item_ref": "../../etc/passwd"})),
            (ann.post(f"{P}/groups/{g}/members", json={"username": "zed", "role": "God"})),
            (ann.post(f"{P}/groups/{g}/members", json={"username": "", "role": "Viewer"})),
            (e.c("root").post(f"{P}/groups", json={"name": "x"})),
            (e.c("root").post(f"{P}/groups", json={"name": "n" * 81})),
            (e.c("root").post(f"{P}/groups", json={"name": "okname", "description": "d" * 1001})),
            (e.c("root").post(f"{P}/groups", json={"name": "okname", "members": [{"username": "u%d" % i} for i in range(101)]})),
            (dan.get(f"{P}/tasks", params={"limit": 1000})), (dan.get(f"{P}/tasks", params={"limit": 0})), (dan.get(f"{P}/tasks", params={"offset": -1})),
            (dan.get(f"{P}/threads", params={"status": "weird"})), (dan.get(f"{P}/notifications", params={"limit": 201})),
            (dan.post(f"{P}/notifications/read", json={"ids": list(range(201))})),
        ]
        for i, coro in enumerate(bad):
            r = await coro
            assert r.status_code == 422, (i, r.status_code, r.text[:200])
        th = (await dan.post(f"{P}/groups/{g}/threads", json={"title": "ok"})).json()
        for body in ("", "c" * 4001):
            assert (await dan.post(f"{P}/threads/{th['id']}/comments", json={"body": body})).status_code == 422
        assert (await dan.post(f"{P}/threads/{th['id']}/comments", json={"body": "c" * 4000})).status_code == 201
        # semantic checks
        assert (await e.c("root").post(f"{P}/groups", json={"name": "Okname", "members": [{"username": "ghost"}]})).status_code == 400
        gname = f"dup{next(_n)}"
        assert (await e.c("root").post(f"{P}/groups", json={"name": gname})).status_code == 201
        assert (await e.c("root").post(f"{P}/groups", json={"name": gname.upper()})).status_code == 409
        assert (await ann.post(f"{P}/groups/{g}/members", json={"username": "nobody-here", "role": "Viewer"})).status_code == 404
        assert (await ann.post(f"{P}/groups/{g}/members", json={"username": "BOB", "role": "Viewer"})).status_code == 409
        assert (await dan.get(f"{P}/threads/999999")).status_code == 404
        assert (await ann.patch(f"{P}/tasks/999999", json={"title": "x"})).status_code == 404
        # patch semantics: explicit null clears the due date / assignee; null on a required field is refused
        t = (await ann.post(f"{P}/groups/{g}/tasks", json={"title": "p", "due_date": "2030-01-02", "assignee_id": USERS["cat"][0]})).json()
        assert t["due_date"] == "2030-01-02"
        r = (await ann.patch(f"{P}/tasks/{t['id']}", json={"due_date": None, "assignee_id": None})).json()
        assert r["due_date"] is None and r["assignee_id"] is None and r["assignee_name"] is None
        assert (await ann.patch(f"{P}/tasks/{t['id']}", json={"status": None})).status_code == 422
        # pagination envelope, filters and ordering
        for i, (p, s) in enumerate([("low", "todo"), ("urgent", "doing"), ("high", "done")]):
            await ann.post(f"{P}/groups/{g}/tasks", json={"title": f"flt{i}", "priority": p, "status": s, "assignee_id": USERS["bob"][0]})
        page = (await dan.get(f"{P}/tasks", params={"group_id": g, "assignee_id": USERS["bob"][0], "limit": 2})).json()
        assert page["total"] == 3 and len(page["items"]) == 2 and [x["priority"] for x in page["items"]] == ["urgent", "high"] and page["limit"] == 2
        assert (await dan.get(f"{P}/tasks", params={"group_id": g, "assignee_id": USERS["bob"][0], "limit": 2, "offset": 2})).json()["items"][0]["priority"] == "low"
        assert [x["title"] for x in (await dan.get(f"{P}/tasks", params={"group_id": g, "priority": "urgent", "status": "doing"})).json()["items"]] == ["flt1"]
        assert (await dan.get(f"{P}/tasks", params={"group_id": g, "unassigned": "true"})).json()["total"] >= 1
        assert (await dan.get(f"{P}/tasks", params={"group_id": g, "q": "flt%"})).json()["total"] == 0              # LIKE wildcards are escaped
        # username search: any signed-in user
        assert (await ann.get(f"{P}/users", params={"q": "ze"})).json()["items"][0]["username"] == "zed"
        assert (await dan.get(f"{P}/users")).status_code == 200
        ov = (await dan.get(f"{P}/overview")).json()
        assert ov["groups"] >= 1 and "todo" in ov["tasks_by_status"]
        assert (await dan.get(f"{P}/status")).json()["can_create_groups"] is True
    run(go())



# ------------------------------------------------------------------------------------------------ assign -> submit -> review
def test_task_assign_submit_review_flow():
    async def go():
        e = await env()
        g = await e.group()
        ann, cat, dan, bob = (USERS[n][0] for n in ("ann", "cat", "dan", "bob"))
        # only an Admin hands out tasks (to users or other admins)
        for who in ("eve", "dan", "cat", "bob"):
            assert (await e.c(who).post(f"{P}/groups/{g}/tasks", json={"title": "x", "assignee_id": cat})).status_code == 403, who
        t = (await e.c("ann").post(f"{P}/groups/{g}/tasks", json={"title": "check run", "assignee_id": cat})).json()
        k = t["id"]
        # a non-assignee cannot hand in the result; the assignee can start, then submit with evidence
        assert (await e.c("dan").post(f"{P}/tasks/{k}/submit", json={"note": "mine"})).status_code == 403
        assert (await e.c("cat").patch(f"{P}/tasks/{k}", json={"status": "doing"})).status_code == 200
        assert (await e.c("cat").post(f"{P}/tasks/{k}/submit", json={"note": ""})).status_code == 422
        r = await e.c("cat").post(f"{P}/tasks/{k}/submit", json={"note": "p99 is 4 ms, see run", "evidence": [{"type": "run", "ref": "run-9", "label": "baseline"}]})
        assert r.status_code == 200 and r.json()["status"] == "review" and r.json()["result_note"].startswith("p99")
        assert r.json()["evidence"][-1]["ref"] == "run-9" and r.json()["evidence"][-1]["by"] == "cat"
        # while in review the assignee can no longer move it; only the Admin decides
        assert (await e.c("cat").patch(f"{P}/tasks/{k}", json={"status": "doing"})).status_code == 409
        assert (await e.c("bob").post(f"{P}/tasks/{k}/review", json={"decision": "approve"})).status_code == 403
        assert (await e.c("ann").post(f"{P}/tasks/{k}/review", json={"decision": "changes", "note": "add the compare"})).json()["status"] == "doing"
        assert (await e.c("ann").post(f"{P}/tasks/{k}/review", json={"decision": "approve"})).status_code == 409        # nothing submitted now
        await e.c("cat").post(f"{P}/tasks/{k}/submit", json={"note": "compare added"})
        d = (await e.c("ann").post(f"{P}/tasks/{k}/review", json={"decision": "approve", "note": "good"})).json()
        assert d["status"] == "done" and d["reviewed_by_name"] == "ann"
        assert (await e.c("cat").post(f"{P}/tasks/{k}/submit", json={"note": "again"})).status_code == 409
        got = (await e.c("cat").get(f"{P}/tasks/{k}")).json()
        assert [c["body"].split(":")[0] for c in got["comments"]["items"]] == ["Result submitted", "Changes requested", "Result submitted", "Approved"]
        # the assignee was told about the decisions, the Admin about the submissions
        kinds = [n["text"] for n in (await e.c("cat").get(f"{P}/notifications")).json()["items"]]
        assert any("asked for changes" in x for x in kinds) and any("approved" in x for x in kinds)
        assert any("submitted a result" in n["text"] for n in (await e.c("ann").get(f"{P}/notifications")).json()["items"])
    run(go())


def test_admin_cannot_review_own_result_when_another_admin_exists():
    async def go():
        e = await env()
        g = await e.group()
        ann = USERS["ann"][0]
        # ann (Admin) makes a task for herself and submits; a second Admin exists (bob promoted) -> bob must review
        t = (await e.c("ann").post(f"{P}/groups/{g}/tasks", json={"title": "self", "assignee_id": ann})).json()
        await e.c("ann").post(f"{P}/tasks/{t['id']}/submit", json={"note": "done"})
        assert (await e.c("ann").patch(f"{P}/groups/{g}/members/{USERS['bob'][0]}", json={"role": "Admin"})).status_code == 200
        assert (await e.c("ann").post(f"{P}/tasks/{t['id']}/review", json={"decision": "approve"})).status_code == 403
        assert (await e.c("bob").post(f"{P}/tasks/{t['id']}/review", json={"decision": "approve"})).json()["status"] == "done"
        # a sole Admin can still approve their own (nobody else could)
        g2 = await e.group()
        await e.sql("DELETE FROM ws_members WHERE group_id = :g AND role = 'Admin' AND user_id <> :u", g=g2, u=ann)     # ann is the only Admin left
        t2 = (await e.c("ann").post(f"{P}/groups/{g2}/tasks", json={"title": "solo", "assignee_id": ann})).json()
        await e.c("ann").post(f"{P}/tasks/{t2['id']}/submit", json={"note": "ok"})
        assert (await e.c("ann").post(f"{P}/tasks/{t2['id']}/review", json={"decision": "approve"})).status_code == 200
    run(go())
