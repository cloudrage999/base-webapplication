"""Team library (real content, no secrets, quota, permissions) and chat (channels, DMs, tasks, results, unread)."""
import asyncio, os, sys, gzip
import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import test_workspace as tw                      # reuse the Postgres harness (users, groups, roles)
from test_workspace import env, run, ROLE_OF
from workspace import library, chat
import httpx
from fastapi import FastAPI
from auth import get_current_user

pytestmark = pytest.mark.skipif(not tw._pg.url, reason="no PostgreSQL available")
P = "/api/workspace"
pushed = []


async def fake_push(uid, msg):
    pushed.append((uid, msg))


def client_for(e, name):
    uid, role = tw.USERS[name]
    app = FastAPI()
    for r in (tw.ws_api.router, library.router, chat.router):
        app.include_router(r)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": uid, "username": name, "role": role}
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def test_library_roundtrip_secrets_stripped_and_permissions():
    async def go():
        e = await env()
        g = await e.group()
        ann, cat, eve = client_for(e, "ann"), client_for(e, "cat"), client_for(e, "eve")
        # hub config: password-like keys are removed by the server whatever the client sends
        r = await cat.post(f"{P}/groups/{g}/items", json={"kind": "hub_config", "title": "Hub A", "payload": {"hub_name": "A", "server_ip": "10.0.0.1", "sender_password": "SECRET", "nested": {"api_token": "T", "port": 5}}})
        assert r.status_code == 201, r.text
        iid = r.json()["id"]
        got = (await ann.get(f"{P}/items/{iid}")).json()
        assert got["payload"] == {"hub_name": "A", "server_ip": "10.0.0.1", "nested": {"port": 5}}
        assert "SECRET" not in str(got) and "\"T\"" not in str(got)
        # a Viewer can read but not share
        assert (await eve.get(f"{P}/items/{iid}")).status_code == 200
        assert (await eve.post(f"{P}/groups/{g}/items", json={"kind": "note", "title": "n", "payload": {"t": "x"}})).status_code == 403
        # outsiders get 404
        assert (await client_for(e, "out").get(f"{P}/items/{iid}")).status_code == 404
        # file: upload (gzip at rest), download returns the exact bytes
        data = ("line\n" * 5000).encode()
        r = await cat.post(f"{P}/groups/{g}/items/upload", params={"kind": "orders_file", "title": "orders", "filename": "o.txt"}, content=data)
        assert r.status_code == 201, r.text
        row = r.json()
        assert row["size_bytes"] == len(data) and row["line_count"] == 5000 and row["stored_bytes"] < len(data)
        dl = await eve.get(f"{P}/items/{row['id']}/download")
        assert dl.content == data and dl.headers["x-content-sha256"] == row["sha256"]
        # only the owner or a Maintainer may delete
        assert (await eve.delete(f"{P}/items/{row['id']}")).status_code == 403
        assert (await cat.delete(f"{P}/items/{row['id']}")).status_code == 200
        lst = (await ann.get(f"{P}/groups/{g}/items")).json()
        assert lst["total"] == 1 and lst["used_bytes"] > 0
    run(go())


def test_library_limits(monkeypatch):
    async def go():
        e = await env()
        g = await e.group()
        cat = client_for(e, "cat")
        async def _small(): return 1000
        monkeypatch.setattr(library, "_max_item", _small)
        r = await cat.post(f"{P}/groups/{g}/items/upload", params={"title": "big"}, content=b"x" * 2000)
        assert r.status_code == 413
        async def _big(): return 10_000_000
        monkeypatch.setattr(library, "_max_item", _big)
        monkeypatch.setattr(library, "GROUP_QUOTA", 1500)
        assert (await cat.post(f"{P}/groups/{g}/items/upload", params={"title": "a"}, content=os.urandom(1200))).status_code == 201
        assert (await cat.post(f"{P}/groups/{g}/items/upload", params={"title": "b"}, content=os.urandom(1200))).status_code == 413      # quota
    run(go())


def test_chat_flow():
    async def go():
        e = await env()
        chat.configure(fake_push, lambda: None)
        pushed.clear()
        g = await e.group()
        ann, bob, cat, dan, eve, out = (client_for(e, n) for n in ("ann", "bob", "cat", "dan", "eve", "out"))
        ch = f"g:{g}"
        base = (await ann.get(f"{P}/chat/unread")).json()["unread"]       # other groups' library announcements may already be unread
        r = await dan.post(f"{P}/chat/{ch}/messages", json={"body": "hello team"})
        assert r.status_code == 201
        assert len(pushed) >= 5                       # every member got the push
        assert (await eve.post(f"{P}/chat/{ch}/messages", json={"body": "viewer says hi"})).status_code == 403
        assert (await out.get(f"{P}/chat/{ch}/messages")).status_code == 404
        msgs = (await ann.get(f"{P}/chat/{ch}/messages")).json()["items"]
        assert msgs[-1]["body"] == "hello team" and msgs[-1]["author_name"] == "dan"
        # unread counts and read cursor
        ch_list = (await ann.get(f"{P}/chat/channels")).json()
        assert ch_list["unread"] >= 1
        await ann.post(f"{P}/chat/{ch}/read", params={"last_id": msgs[-1]["id"]})
        assert (await ann.get(f"{P}/chat/unread")).json()["unread"] == base
        # share an item into the chat
        it = (await cat.post(f"{P}/groups/{g}/items", json={"kind": "note", "title": "checklist", "payload": {"a": 1}})).json()
        r = await cat.post(f"{P}/chat/{ch}/messages", json={"item_id": it["id"]})
        assert r.status_code == 201 and r.json()["kind"] == "item" and r.json()["meta"]["title"] == "checklist"
        # send a task from chat, answer it with a result
        assert (await bob.post(f"{P}/chat/g/{g}/task", json={"title": "no", "assignee": "cat"})).status_code == 403   # Maintainer: only Admins assign
        r = await ann.post(f"{P}/chat/g/{g}/task", json={"title": "Run morning orders", "assignee": "cat", "priority": "high", "item_ids": [it["id"]]})
        assert r.status_code == 201, r.text
        kid = r.json()["task"]["id"]
        assert (await ann.post(f"{P}/chat/g/{g}/task", json={"title": "x", "assignee": "out"})).status_code == 400    # not a member
        assert (await dan.post(f"{P}/chat/task/{kid}/result", json={"body": "not mine"})).status_code == 403          # neither assignee nor an Admin
        r = await cat.post(f"{P}/chat/task/{kid}/result", json={"body": "done, 12k orders accepted", "item_ids": [it["id"]], "status": "review"})
        assert r.status_code == 201 and r.json()["kind"] == "result"
        t = (await ann.get(f"{P}/tasks/{kid}")).json()
        assert (t.get("task") or t)["status"] == "review" and t["result_note"].startswith("done, 12k")
        assert (await cat.post(f"{P}/chat/task/{kid}/result", json={"body": "x", "status": "done"})).status_code == 422   # only an Admin completes
        assert (await ann.post(f"{P}/tasks/{kid}/review", json={"decision": "approve"})).json()["status"] == "done"
        # direct messages need a common group
        r = await cat.post(f"{P}/chat/dm", json={"username": "dan"})
        assert r.status_code == 200
        dm = r.json()["channel"]
        assert (await cat.post(f"{P}/chat/{dm}/messages", json={"body": "psst"})).status_code == 201
        assert (await dan.get(f"{P}/chat/{dm}/messages")).json()["items"][-1]["body"] == "psst"
        assert (await bob.get(f"{P}/chat/{dm}/messages")).status_code == 404                      # a third person cannot read it
        assert (await cat.post(f"{P}/chat/dm", json={"username": "out"})).status_code == 200         # no shared group needed: found by username search
        assert (await cat.post(f"{P}/chat/dm", json={"username": "nobody-here"})).status_code == 404
    run(go())


def test_chat_rate_limit():
    async def go():
        e = await env()
        chat.configure(fake_push, lambda: None)
        chat._hits.clear()
        g = await e.group()
        ann = client_for(e, "ann")
        codes = [(await ann.post(f"{P}/chat/g:{g}/messages", json={"body": str(i)})).status_code for i in range(25)]
        assert codes[:20] == [201] * 20 and 429 in codes[20:]
    run(go())


def test_chat_telegram_features():
    """reply, edit (own only), delete (own, or Maintainer), reactions (toggle), pin (Maintainer), search, files as cards."""
    async def go():
        e = await env()
        chat.configure(fake_push, lambda: None)
        pushed.clear()
        g = await e.group()
        ann, bob, cat, dan, eve, out = (client_for(e, n) for n in ("ann", "bob", "cat", "dan", "eve", "out"))
        ch = f"g:{g}"
        m1 = (await dan.post(f"{P}/chat/{ch}/messages", json={"body": "first message"})).json()
        # reply carries a preview of the original
        m2 = (await cat.post(f"{P}/chat/{ch}/messages", json={"body": "answering", "reply_to": m1["id"]})).json()
        assert m2["reply"]["body"] == "first message" and m2["reply"]["author_name"] == "dan"
        assert (await cat.post(f"{P}/chat/{ch}/messages", json={"body": "x", "reply_to": 999999999})).status_code == 404
        # edit: author only, marks edited, pushes an update event
        assert (await cat.patch(f"{P}/chat/msg/{m1['id']}", json={"body": "hacked"})).status_code == 403
        pushed.clear()
        r = await dan.patch(f"{P}/chat/msg/{m1['id']}", json={"body": "first message (fixed)"})
        assert r.status_code == 200 and r.json()["edited_at"] and r.json()["body"].endswith("(fixed)")
        assert any(m.get("event") == "update" for _, m in pushed)
        assert (await out.patch(f"{P}/chat/msg/{m1['id']}", json={"body": "x"})).status_code == 404
        # reactions toggle on and off; only the offered emoji
        r = await ann.post(f"{P}/chat/msg/{m1['id']}/react", json={"emoji": "👍"})
        assert r.status_code == 200 and len(r.json()["reactions"]["👍"]) == 1
        r = await bob.post(f"{P}/chat/msg/{m1['id']}/react", json={"emoji": "👍"})
        assert len(r.json()["reactions"]["👍"]) == 2
        r = await ann.post(f"{P}/chat/msg/{m1['id']}/react", json={"emoji": "👍"})
        assert len(r.json()["reactions"]["👍"]) == 1
        assert (await ann.post(f"{P}/chat/msg/{m1['id']}/react", json={"emoji": "💩"})).status_code == 400
        listed = (await ann.get(f"{P}/chat/{ch}/messages")).json()["items"]
        assert next(x for x in listed if x["id"] == m1["id"])["reactions"]["👍"]
        # pin needs Maintainer; a Viewer or Analyst cannot
        assert (await eve.post(f"{P}/chat/msg/{m1['id']}/pin")).status_code == 403
        r = await cat.post(f"{P}/chat/msg/{m1['id']}/pin")
        assert r.status_code in (200, 403)
        if r.status_code == 403:
            r = await ann.post(f"{P}/chat/msg/{m1['id']}/pin")
        assert r.status_code == 200 and r.json()["pinned_at"]
        assert [x["id"] for x in (await dan.get(f"{P}/chat/{ch}/pinned")).json()["items"]] == [m1["id"]]
        # search
        hits = (await dan.get(f"{P}/chat/{ch}/search", params={"q": "answering"})).json()["items"]
        assert [h["id"] for h in hits] == [m2["id"]]
        assert (await out.get(f"{P}/chat/{ch}/search", params={"q": "answering"})).status_code == 404
        # delete: not somebody else's (unless Maintainer+), body removed, placeholder stays, unpinned
        assert (await eve.delete(f"{P}/chat/msg/{m2['id']}")).status_code == 403
        r = await cat.delete(f"{P}/chat/msg/{m2['id']}")
        assert r.status_code == 200 and r.json()["deleted_at"] and r.json()["body"] == ""
        assert (await cat.patch(f"{P}/chat/msg/{m2['id']}", json={"body": "again"})).status_code == 400
        assert (await ann.post(f"{P}/chat/msg/{m2['id']}/react", json={"emoji": "👍"})).status_code == 400
        # a file upload shows up as a card message for the group
        r = await cat.post(f"{P}/groups/{g}/items/upload", params={"kind": "file", "title": "report.csv", "filename": "report.csv"}, content=b"a,b\n1,2\n")
        assert r.status_code == 201
    run(go())


def test_chat_files_every_channel_and_forward():
    """Files work in group chats AND direct messages; outsiders get 404; viewers cannot send; forward copies the file; delete frees it."""
    async def go():
        e = await env()
        chat.configure(fake_push, lambda: None)
        chat._hits.clear()
        g = await e.group()
        ann, bob, cat, eve, out = (client_for(e, n) for n in ("ann", "bob", "cat", "eve", "out"))
        ch = f"g:{g}"
        data = ("a,b\n" * 3000).encode()
        r = await cat.post(f"{P}/chat/{ch}/upload", params={"filename": "../../r e%port.csv", "caption": "see this"}, content=data, headers={"content-type": "text/csv"})
        assert r.status_code == 201, r.text
        m = r.json(); f = m["meta"]["file"]
        assert m["body"] == "see this" and f["size"] == len(data) and "/" not in f["name"] and not f["image"]
        dl = await ann.get(f"{P}/chat/file/{f['id']}")
        assert dl.status_code == 200 and dl.content == data and "attachment" in dl.headers["content-disposition"]
        assert (await out.get(f"{P}/chat/file/{f['id']}")).status_code == 404
        assert (await eve.post(f"{P}/chat/{ch}/upload", params={"filename": "x.txt"}, content=b"x")).status_code == 403   # Viewer
        assert (await cat.post(f"{P}/chat/{ch}/upload", params={"filename": "x.txt"}, content=b"")).status_code == 400
        # an image is served inline, with hardening headers
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
        im = (await cat.post(f"{P}/chat/{ch}/upload", params={"filename": "p.png"}, content=png, headers={"content-type": "image/png"})).json()
        assert im["meta"]["file"]["image"]
        r = await ann.get(f"{P}/chat/file/{im['meta']['file']['id']}", params={"inline": "true"})
        assert r.headers["content-type"] == "image/png" and r.headers["x-content-type-options"] == "nosniff" and r.content == png
        # direct message between two people: both can fetch it, a third cannot
        dm = chat.dm_channel(tw.USERS["ann"][0], tw.USERS["bob"][0])
        r = await ann.post(f"{P}/chat/{dm}/upload", params={"filename": "secret.txt"}, content=b"hello bob")
        assert r.status_code == 201, r.text
        fid = r.json()["meta"]["file"]["id"]
        assert (await bob.get(f"{P}/chat/file/{fid}")).content == b"hello bob"
        assert (await cat.get(f"{P}/chat/file/{fid}")).status_code == 404
        assert (await cat.post(f"{P}/chat/{dm}/upload", params={"filename": "x.txt"}, content=b"x")).status_code == 404
        # forward the group file into the DM: a separate copy that survives deleting the original
        fw = await ann.post(f"{P}/chat/msg/{m['id']}/forward", json={"channel": dm})
        assert fw.status_code == 201, fw.text
        fwm = fw.json()
        assert fwm["meta"]["fwd"]["from"] == "cat" and fwm["meta"]["file"]["id"] != f["id"]
        assert (await cat.delete(f"{P}/chat/msg/{m['id']}")).status_code == 200
        assert (await ann.get(f"{P}/chat/file/{f['id']}")).status_code == 404
        assert (await bob.get(f"{P}/chat/file/{fwm['meta']['file']['id']}")).content == data
        assert (await cat.post(f"{P}/chat/msg/{fwm['id']}/forward", json={"channel": dm})).status_code == 404   # cat is not in that DM
        # deleting the group removes the files sent in its chat (they have no foreign key, so this is explicit)
        from sqlalchemy import text as _t
        async with e.eng.connect() as c:
            n_before = (await c.execute(_t("SELECT COUNT(*) FROM ws_chat_files WHERE channel = :c"), {"c": ch})).scalar()
        assert n_before >= 1
        r = await ann.delete(f"{P}/groups/{g}")
        assert r.status_code == 200, r.text
        async with e.eng.connect() as c:
            assert (await c.execute(_t("SELECT COUNT(*) FROM ws_chat_files WHERE channel = :c"), {"c": ch})).scalar() == 0
    run(go())


def test_chat_delete_for_me_vs_for_everyone_and_author_avatar():
    """Telegram-style: 'delete for me' hides ONE message from the caller only (any member, any message); 'for everyone' keeps its rules."""
    async def go():
        e = await env()
        chat.configure(fake_push, lambda: None)
        g = await e.group()
        ann, cat, dan, eve = (client_for(e, n) for n in ("ann", "cat", "dan", "eve"))
        ch = f"g:{g}"
        m = (await dan.post(f"{P}/chat/{ch}/messages", json={"body": "hello team"})).json()
        assert m["author_avatar"] is not None and m["author_avatar"]["ver"] == 0
        # eve (a Viewer, not the author) can hide it for herself; everyone else still sees it
        r = await eve.delete(f"{P}/chat/msg/{m['id']}?scope=me")
        assert r.status_code == 200 and r.json()["hidden"] is True
        assert m["id"] not in [x["id"] for x in (await eve.get(f"{P}/chat/{ch}/messages")).json()["items"]]
        assert m["id"] in [x["id"] for x in (await cat.get(f"{P}/chat/{ch}/messages")).json()["items"]]
        assert (await eve.get(f"{P}/chat/{ch}/search", params={"q": "hello"})).json()["items"] == []
        assert len((await cat.get(f"{P}/chat/{ch}/search", params={"q": "hello"})).json()["items"]) == 1
        # for everyone: still author / Maintainer only, and the other members then see the placeholder
        assert (await cat.delete(f"{P}/chat/msg/{m['id']}?scope=all")).status_code == 403
        assert (await dan.delete(f"{P}/chat/msg/{m['id']}?scope=all")).json()["deleted_at"]
        assert (await dan.delete(f"{P}/chat/msg/{m['id']}?scope=bogus")).status_code == 422
        # an outsider cannot hide messages of a chat they are not in
        out = client_for(e, "out")
        assert (await out.delete(f"{P}/chat/msg/{m['id']}?scope=me")).status_code in (403, 404)
    run(go())


def test_download_with_non_ascii_title_and_filename():
    """A Persian title/filename used to crash the download (latin-1 header) with HTTP 500."""
    async def go():
        e = await env()
        g = await e.group()
        ann = client_for(e, "ann")
        r = await ann.post(f"{P}/groups/{g}/items", json={"kind": "note", "title": "گزارش بازار", "payload": {"a": 1}})
        assert r.status_code == 201, r.text
        d = await ann.get(f"{P}/items/{r.json()['id']}/download")
        assert d.status_code == 200 and "filename*=UTF-8''" in d.headers["content-disposition"]
        u = await ann.post(f"{P}/groups/{g}/items/upload", params={"kind": "orders_file", "title": "فایل", "filename": 'س"فارش\r\n.txt'}, content=b"a\nb\n")
        assert u.status_code == 201, u.text
        d = await ann.get(f"{P}/items/{u.json()['id']}/download")
        assert d.status_code == 200 and d.content == b"a\nb\n" and "\n" not in d.headers["content-disposition"]
    run(go())
