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
        await c.execute(text("CREATE TABLE IF NOT EXISTS demo_docs (id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL)"))
    # a product object that can be shared: what a project registers for its own objects
    ws_api.register_shareable("doc", "SELECT owner_id FROM demo_docs WHERE id = :r", int_ref=True)
    st = Store(eng)
    await st.ensure_schema()
    await st.ensure_schema()          # idempotent bootstrap
    ws_api.init(st)
    return Env(eng, st)


P = "/api/workspace"
ORDER_SHARE = {"item_type": "link", "item_ref": "file-1", "title": "morning notes"}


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
                  await e.c("out").post(f"{P}/groups/{g}/threads", json={"title": "t"}),
                  await e.c("out").get(f"{P}/threads", params={"group_id": g}), await e.c("out").get(f"{P}/activity", params={"group_id": g})):
            assert r.status_code == 404, r.text
        assert all(x["id"] != g for x in (await e.c("out").get(f"{P}/groups")).json()["items"])
        assert any(x["id"] == g for x in (await e.c("root").get(f"{P}/groups")).json()["items"])     # platform admin sees every group
        assert (await e.c("root").post(f"{P}/groups/{g}/threads", json={"title": "by platform admin"})).status_code == 201
        assert (await e.c("out").get(f"{P}/audit")).status_code == 403
        assert (await e.c("root").get(f"{P}/audit")).status_code == 200

        dan, cat = USERS["dan"][0], USERS["cat"][0]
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
        # any member may leave
        assert (await e.c("cat").delete(f"{P}/groups/{g}/members/{cat}")).status_code == 200
        assert (await e.c("cat").get(f"{P}/groups/{g}")).status_code == 404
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
        # resolving notifies the author
        await e.c("bob").post(f"{P}/threads/{th['id']}/resolve")
        assert "resolved" in (await notes("dan"))["items"][0]["text"]
        # sharing notifies the other members, not the sharer
        await e.c("cat").post(f"{P}/groups/{g}/shares", json={**ORDER_SHARE, "item_ref": "n1"})
        assert (await notes("eve"))["items"][0]["kind"] == "share" and all(x["kind"] != "share" for x in (await notes("cat"))["items"])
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
        # ownership: a registered object type is checked against its owner (here "doc", see env())
        await e.sql("INSERT INTO demo_docs (id, owner_id) VALUES (9001, :o), (9002, :o) ON CONFLICT DO NOTHING", o=USERS["cat"][0])
        sc = {"item_type": "doc", "item_ref": "9001", "title": "Release checklist", "permission": "comment"}
        assert (await e.c("bob").post(f"{P}/groups/{g1}/shares", json=sc)).status_code == 403          # Maintainer, but not the owner
        r = await e.c("cat").post(f"{P}/groups/{g1}/shares", json=sc)
        assert r.status_code == 201 and r.json()["permission"] == "comment"
        assert (await e.c("cat").post(f"{P}/groups/{g1}/shares", json=sc)).status_code == 409          # already shared
        assert (await e.c("cat").post(f"{P}/groups/{g1}/shares", json={**sc, "item_ref": "424242"})).status_code == 404
        assert (await e.c("cat").post(f"{P}/groups/{g1}/shares", json={**sc, "item_ref": "9002", "title": "doc 2"})).status_code == 201
        assert (await e.c("cat").post(f"{P}/groups/{g1}/shares", json={**ORDER_SHARE, "item_ref": "l1"})).status_code == 201
        assert (await e.c("bob").post(f"{P}/groups/{g1}/shares", json={**ORDER_SHARE, "item_ref": "l2"})).status_code == 201   # links: nothing to own
        assert (await e.c("root").post(f"{P}/groups/{g1}/shares", json={"item_type": "doc", "item_ref": "9001", "title": "again"})).status_code == 409
        # only a snapshot of type/ref/title/permission is ever stored: secrets in the body are refused, not kept
        for extra in ({"password": "hunter2"}, {"credentials": {"u": "x"}}, {"content": "all my notes"}):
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
        assert {x["item_type"] for x in (await e.c("eve").get(f"{P}/shares", params={"item_type": "doc"})).json()["items"]} == {"doc"}
        # unsharing removes it from view
        sid = next(x["id"] for x in rows["items"] if x["shared_by_name"] == "cat")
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
        sh = (await e.c("cat").post(f"{P}/groups/{g}/shares", json=ORDER_SHARE)).json()
        await e.c("cat").patch(f"{P}/shares/{sh['id']}", json={"permission": "edit"})
        await e.c("ann").patch(f"{P}/groups/{g}", json={"description": "new"})
        await e.c("ann").post(f"{P}/groups/{g}/members", json={"username": "zed", "role": "Viewer"})
        await e.c("ann").patch(f"{P}/groups/{g}/members/{USERS['zed'][0]}", json={"role": "Tester"})
        await e.c("ann").delete(f"{P}/groups/{g}/members/{USERS['zed'][0]}")
        await e.c("cat").delete(f"{P}/shares/{sh['id']}")
        # refused attempts leave no row
        n_before = len(await e.sql("SELECT 1 FROM ws_audit WHERE group_id = :g", g=g))
        assert (await e.c("eve").post(f"{P}/groups/{g}/threads", json={"title": "no"})).status_code == 403
        assert (await e.c("dan").post(f"{P}/groups/{g}/threads", json={"title": ""})).status_code == 422
        assert len(await e.sql("SELECT 1 FROM ws_audit WHERE group_id = :g", g=g)) == n_before

        rows = (await e.c("ann").get(f"{P}/groups/{g}/audit", params={"limit": 200})).json()["items"]
        actions = [r["action"] for r in rows][::-1]
        assert actions == ["group.create", "thread.create", "comment.create", "thread.resolved", "thread.reopen", "share.create",
                           "share.update", "group.update", "member.add", "member.role", "member.remove", "share.delete"]
        by = {r["action"]: r for r in rows}
        assert by["thread.create"]["actor_name"] == "dan" and by["thread.create"]["actor_id"] == dan and by["thread.create"]["at"]
        assert by["comment.create"]["detail"]["mentions"] == ["bob"] and "hello" not in str(by["comment.create"]["detail"])    # no bodies in the log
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
    run(go())


# ------------------------------------------------------------------------------------------------ limits & validation
def test_input_limits_and_validation():
    async def go():
        e = await env()
        g = await e.group()
        ann, dan = e.c("ann"), e.c("dan")
        bad = [
            (dan.post(f"{P}/groups/{g}/threads", json={"title": "x" * 201})),
            (dan.post(f"{P}/groups/{g}/threads", json={"title": "x", "body": "b" * 4001})),
            (dan.post(f"{P}/groups/{g}/threads", json={"title": "x", "target_type": "doc"})),                       # needs a ref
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
            (dan.get(f"{P}/threads", params={"limit": 1000})), (dan.get(f"{P}/threads", params={"limit": 0})), (dan.get(f"{P}/threads", params={"offset": -1})),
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
        # username search: any signed-in user
        assert (await ann.get(f"{P}/users", params={"q": "ze"})).json()["items"][0]["username"] == "zed"
        assert (await dan.get(f"{P}/users")).status_code == 200
        ov = (await dan.get(f"{P}/overview")).json()
        assert ov["groups"] >= 1 and "open_threads" in ov and "tasks_by_status" not in ov
        assert (await dan.get(f"{P}/status")).json()["can_create_groups"] is True
    run(go())
