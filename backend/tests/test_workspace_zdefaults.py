"""Default team group (Administrators only), retiring the old per-user groups, leave/hand-over, user search, DMs, live admin notice."""
import os, sys
import pytest
sys.path.insert(0, os.path.dirname(__file__)); sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import test_workspace as tw
from test_workspace import env, run
from workspace import defaults
import admin_events

pytestmark = pytest.mark.skipif(not tw._pg.url, reason="no PostgreSQL available")


def test_default_groups_and_admin_events():
    async def go():
        e = await env()
        await e.sql("INSERT INTO users (id, username, role) VALUES (21, 'adm2', 'admin'), (22, 'newbie', 'user') ON CONFLICT DO NOTHING")
        defaults.init(e.eng)
        r = await defaults.sync_all()
        assert r["admins"] >= 2
        again = await defaults.sync_all()
        assert again["admins"] == r["admins"]                              # idempotent
        admins = await e.sql("SELECT user_id FROM ws_members m JOIN ws_groups g ON g.id = m.group_id WHERE g.kind = 'admins'")
        assert {a[0] for a in admins} == {1, 21}                           # exactly the admins
        # a new plain user gets NO automatic group
        await e.sql("INSERT INTO users (id, username, role) VALUES (23, 'fresh', 'user')")
        await defaults.on_user_created(23, "fresh", "user", {"user_id": 1, "username": "root"})
        assert not (await e.sql("SELECT 1 FROM ws_groups WHERE kind = 'user'"))
        # new admin joins Administrators; demotion removes them
        await e.sql("INSERT INTO users (id, username, role) VALUES (24, 'adm3', 'admin')")
        await defaults.on_user_created(24, "adm3", "admin", {"user_id": 1, "username": "root"})
        assert (await e.sql("SELECT 1 FROM ws_members m JOIN ws_groups g ON g.id = m.group_id WHERE g.kind='admins' AND m.user_id = 24"))
        await e.sql("UPDATE users SET role = 'user' WHERE id = 24")
        await defaults.on_user_changed(24, "adm3", "user", True)
        assert not (await e.sql("SELECT 1 FROM ws_members m JOIN ws_groups g ON g.id = m.group_id WHERE g.kind='admins' AND m.user_id = 24"))
        assert not (await e.sql("SELECT 1 FROM ws_groups WHERE kind = 'user'"))
        # default groups are protected
        gid = (await e.sql("SELECT id FROM ws_groups WHERE kind = 'admins'"))[0][0]
        c = e.c("root")
        assert (await c.delete(f"/api/workspace/groups/{gid}")).status_code == 409
        assert (await c.patch(f"/api/workspace/groups/{gid}", json={"name": "Renamed group"})).status_code == 409
        assert (await c.delete(f"/api/workspace/groups/{gid}/members/21")).status_code == 409
        # live notice goes to the OTHER admins only
        sent = []
        async def push(ids, msg): sent.append((ids, msg))
        n = await admin_events.notify_admins(e.eng, {"user_id": 1, "username": "root"}, "system_config", "root changed X", ["X"], push=push)
        assert n == 1 and sent[0][0] == [21] and sent[0][1]["type"] == "admin_event" and sent[0][1]["keys"] == ["X"]
        notes = await e.sql("SELECT text FROM ws_notifications WHERE user_id = 21 AND kind = 'system'")
        assert notes and "root changed X" in notes[0][0]
        # legacy per-user groups: empty ones vanish, one with real work is kept as an ordinary group
        await e.sql("INSERT INTO ws_groups (id, name, created_by, kind, owner_user_id) VALUES (901, 'old1 team', 1, 'user', 22), (902, 'old2 team', 1, 'user', 23)")
        await e.sql("INSERT INTO ws_members (group_id, user_id, username, role) VALUES (901, 22, 'newbie', 'Tester'), (902, 23, 'fresh', 'Tester')")
        await e.sql("INSERT INTO ws_chat (channel, group_id, author_id, author_name, kind, body) VALUES ('g:902', 902, 23, 'fresh', 'text', 'hello')")
        out = await defaults.sync_all()
        assert out["retired_empty"] == 1 and out["kept_as_normal"] == 1
        assert not (await e.sql("SELECT 1 FROM ws_groups WHERE id = 901"))
        assert (await e.sql("SELECT kind FROM ws_groups WHERE id = 902"))[0][0] == "normal"
    run(go())


def test_leave_handover_search_and_dm():
    async def go():
        import test_workspace_library_chat as lc
        tw.USERS.update({"zoe": (31, "user"), "zack": (32, "user")})
        e = await env()
        P = "/api/workspace"
        e.c = lambda name: lc.client_for(e, name)
        await e.sql("INSERT INTO users (id, username, role, is_active) VALUES (33, 'gone', 'user', FALSE) ON CONFLICT DO NOTHING")
        # any user finds others by name: no self, no disabled accounts, only usernames
        r = (await e.c("zoe").get(f"{P}/users", params={"q": "za"})).json()["items"]
        assert [u["username"] for u in r] == ["zack"] and set(r[0]) <= {"user_id", "username", "member"}
        assert not (await e.c("zoe").get(f"{P}/users", params={"q": "gone"})).json()["items"]
        # a direct chat needs no shared group
        dm = await e.c("zoe").post(f"{P}/chat/dm", json={"username": "zack"})
        assert dm.status_code == 200 and dm.json()["with_name"] == "zack"
        assert (await e.c("zoe").post(f"{P}/chat/dm", json={"username": "gone"})).status_code == 404
        # zoe creates a group with zack; the last Admin leaving hands the group to zack
        g = (await e.c("zoe").post(f"{P}/groups", json={"name": "zoe crew", "members": [{"username": "zack", "role": "Tester"}]})).json()["id"]
        lv = await e.c("zoe").delete(f"{P}/groups/{g}/members/31")
        assert lv.status_code == 200 and lv.json()["new_admin"] == "zack"
        assert (await e.c("zack").get(f"{P}/groups/{g}")).json()["my_role"] == "Admin"
        # the last member leaving removes the group
        gone = await e.c("zack").delete(f"{P}/groups/{g}/members/32")
        assert gone.status_code == 200 and gone.json().get("group_deleted") is True
        assert not (await e.sql(f"SELECT 1 FROM ws_groups WHERE id = {g}"))
    run(go())
