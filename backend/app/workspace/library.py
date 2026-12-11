"""Team library: groups share REAL content with each other (not just a pointer). Kinds of the base:

    note    free text / checklist (JSON)
    json    any JSON document, e.g. an export of one of the app's objects
    file    any file (gzip-compressed at rest)
    report  a report file (HTML, PDF, CSV ...)

A product adds its own kinds at import time with register_kind("scenario", "scenario", json=True).

Credentials are never stored: every key that looks like a secret is stripped on the server, and an importing user types
their own passwords.  Limits protect the database: WS_ITEM_MAX_MB per item (default 64), WS_GROUP_QUOTA_MB per group
(default 1024), 200 items / hour / user."""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import io
import os
import re
import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from auth import get_current_user
from . import api as _api
from . import chat as _chat
from . import quota as _uq
from .store import RANK, Store, WsError, disposition, js

# kind -> (label shown in notices, stored as JSON payload?)
KINDS: Dict[str, tuple] = {"note": ("note", True), "json": ("JSON document", True), "file": ("file", False), "report": ("report", False)}
_KIND_RE = re.compile(r"^[a-z][a-z0-9_]{1,19}$")


def register_kind(kind: str, label: str, json: bool = False) -> None:
    if not _KIND_RE.match(kind):
        raise ValueError(f"bad library kind {kind!r}")
    KINDS[kind] = (label, json)


def _check_kind(kind: str, json: bool) -> str:
    k = KINDS.get(kind)
    if not k or k[1] != json:
        want = sorted(n for n, v in KINDS.items() if v[1] == json)
        raise WsError(400, f"kind must be one of: {', '.join(want)}")
    return kind
_ENV_ITEM_MB = int(os.getenv("WS_ITEM_MAX_MB", "64"))


async def _max_item() -> int:
    """Largest shareable item in bytes: System Configuration WS_ITEM_MAX_MB (editable at runtime), else the environment, else 64 MB."""
    try:
        import app_config
        return max(1, int(float(await app_config.get_config("WS_ITEM_MAX_MB")))) * 1024 * 1024
    except Exception:
        return _ENV_ITEM_MB * 1024 * 1024
GROUP_QUOTA = int(os.getenv("WS_GROUP_QUOTA_MB", "1024")) * 1024 * 1024
MAX_JSON = 2 * 1024 * 1024
SECRET_KEY = re.compile(r"pass(word|wd)?|secret|token|api[_-]?key|credential|private", re.I)
_hits: Dict[int, list] = {}

router = APIRouter(prefix="/api/workspace", route_class=_api._Route)


def scrub(v: Any) -> Any:
    """Remove every key that looks like a secret, at any depth (defence in depth: the UI never sends them)."""
    if isinstance(v, dict):
        return {k: scrub(x) for k, x in v.items() if not SECRET_KEY.search(str(k))}
    if isinstance(v, list):
        return [scrub(x) for x in v]
    return v


def _rate(uid: int) -> None:
    now = time.monotonic()
    h = [t for t in _hits.get(uid, []) if now - t < 3600]
    if len(h) >= 200:
        raise WsError(429, "Too many shares in the last hour")
    h.append(now)
    _hits[uid] = h


class ItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: str = Field(min_length=2, max_length=20)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=2000)
    payload: Dict[str, Any]


_COLS = "id, group_id, kind, title, description, filename, size_bytes, stored_bytes, line_count, sha256, imports, created_by, created_by_name, created_at"


async def _quota(s: Store, c, gid: int, adding: int) -> None:
    used = await s.scalar(c, "SELECT COALESCE(SUM(stored_bytes), 0) FROM ws_items WHERE group_id = :g", g=gid)
    if used + adding > GROUP_QUOTA:
        raise WsError(413, f"This group's library is full ({GROUP_QUOTA // 2**20} MB). Delete something first.")


async def _done(s: Store, c, user, ctx, gid: int, row: dict, verb: str):
    members = [r["user_id"] for r in await s.all(c, "SELECT user_id FROM ws_members WHERE group_id = :g", g=gid)]
    label = KINDS.get(row["kind"], (row["kind"].replace("_", " "),))[0]
    await s.notify(c, user, members, "share", gid, "item", row["id"], f"{user['username']} shared {label} \"{row['title']}\" in {ctx['group']['name']}")
    await s.audit(c, user, "item.create", gid, "item", row["id"], {"kind": row["kind"], "size": row["size_bytes"], "sha256": row["sha256"]})
    await s.activity(c, user, gid, "shared", "item", row["id"], f"{user['username']} shared {label} \"{row['title']}\"")
    # a line in the group's chat, so everybody sees WHO shared WHAT with WHICH group (the item is clickable there)
    size = row.get("size_bytes") or 0
    human = f"{size / 1048576:.1f} MB" if size >= 1048576 else f"{max(size, 1) / 1024:.1f} KB"
    text = f"{user['username']} shared {label} \"{row['title']}\" ({human}) with {ctx['group']['name']}"
    chat_row = await _chat.post(s, c, user, f"g:{gid}", "item", text, group_id=gid, ref_type="item", ref_id=row["id"],
                                meta={"item_kind": row["kind"], "title": row["title"], "size": size})
    return chat_row, members


@router.get("/groups/{gid}/items")
async def list_items(gid: int, kind: Optional[str] = Query(None, max_length=20), q: str = Query("", max_length=60), limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=100000), user=Depends(get_current_user)):
    s = _api.S()
    async with s.engine.connect() as c:
        await s.group_ctx(c, user, gid, "read")
        w = "group_id = :g AND (CAST(:k AS TEXT) IS NULL OR kind = :k) AND (:q = '' OR title ILIKE :lq ESCAPE '\\')"
        lq = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = await s.all(c, f"SELECT {_COLS} FROM ws_items WHERE {w} ORDER BY id DESC LIMIT :l OFFSET :o", g=gid, k=kind, q=q, lq=lq, l=limit, o=offset)
        total = await s.scalar(c, f"SELECT COUNT(*) FROM ws_items WHERE {w}", g=gid, k=kind, q=q, lq=lq)
        used = await s.scalar(c, "SELECT COALESCE(SUM(stored_bytes), 0) FROM ws_items WHERE group_id = :g", g=gid)
    return {"items": rows, "total": total, "limit": limit, "offset": offset, "used_bytes": used, "quota_bytes": GROUP_QUOTA, "max_item_bytes": await _max_item()}


@router.post("/groups/{gid}/items", status_code=201)
async def create_item(gid: int, body: ItemIn, user=Depends(get_current_user)):
    s = _api.S()
    clean = scrub(body.payload)
    raw = js(clean).encode()
    if len(raw) > MAX_JSON:
        raise WsError(413, "Too large for a JSON share (2 MB); share it as a file instead")
    _check_kind(body.kind, json=True)
    _rate(user["user_id"])
    async with s.tx() as c:
        ctx = await s.group_ctx(c, user, gid, "share")
        await _quota(s, c, gid, len(raw))
        await _uq.check(s, c, user["user_id"], len(raw))
        row = await s.one(c, f"INSERT INTO ws_items (group_id, kind, title, description, payload, size_bytes, stored_bytes, sha256, created_by, created_by_name) "
                             f"VALUES (:g, :k, :t, :d, CAST(:p AS JSONB), :n, :n, :h, :u, :un) RETURNING {_COLS}",
                          g=gid, k=body.kind, t=body.title, d=body.description, p=raw.decode(), n=len(raw), h=hashlib.sha256(raw).hexdigest(), u=user["user_id"], un=user["username"])
        announce = await _done(s, c, user, ctx, gid, row, "shared")
    await _chat._announce(s, None, user, f"g:{gid}", announce[0], announce[1])
    return row


@router.post("/groups/{gid}/items/upload", status_code=201)
async def upload_item(gid: int, request: Request, kind: str = Query("file", max_length=20), title: str = Query(..., min_length=1, max_length=200),
                      filename: str = Query("", max_length=200), description: str = Query("", max_length=2000), user=Depends(get_current_user)):
    """Raw request body = the file.  Streamed and gzip-compressed on the fly; refused beyond WS_ITEM_MAX_MB."""
    _check_kind(kind, json=False)
    s = _api.S()
    async with s.engine.connect() as c:
        await s.group_ctx(c, user, gid, "share")
    _rate(user["user_id"])
    max_item = await _max_item()
    async with s.engine.connect() as c:       # a full drive is refused before a single byte is read
        await _uq.check(s, c, user["user_id"], 1)
    buf, size, lines, h = io.BytesIO(), 0, 0, hashlib.sha256()
    gz = gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=5)
    async for chunk in request.stream():
        size += len(chunk)
        if size > max_item:
            raise WsError(413, f"File is larger than {max_item // 2**20} MB.")
        h.update(chunk)
        lines += chunk.count(b"\n")
        await asyncio.to_thread(gz.write, chunk)     # compression releases the GIL; the event loop keeps serving other requests
    await asyncio.to_thread(gz.close)
    if size == 0:
        raise WsError(400, "Empty file")
    data = buf.getvalue()
    async with s.tx() as c:
        ctx = await s.group_ctx(c, user, gid, "share")
        await _quota(s, c, gid, len(data))
        await _uq.check(s, c, user["user_id"], len(data))
        row = await s.one(c, f"INSERT INTO ws_items (group_id, kind, title, description, filename, size_bytes, stored_bytes, line_count, sha256, created_by, created_by_name) "
                             f"VALUES (:g, :k, :t, :d, :f, :n, :sn, :ln, :h, :u, :un) RETURNING {_COLS}",
                          g=gid, k=kind, t=title, d=description, f=re.sub(r"[^\w.\- ]", "_", filename)[:200] or None, n=size, sn=len(data), ln=lines, h=h.hexdigest(), u=user["user_id"], un=user["username"])
        await s.ex(c, "INSERT INTO ws_item_blobs (item_id, data) VALUES (:i, :d)", i=row["id"], d=data)
        announce = await _done(s, c, user, ctx, gid, row, "shared")
    await _chat._announce(s, None, user, f"g:{gid}", announce[0], announce[1])
    return row


async def _item(s: Store, c, user, iid: int, need: str = "read"):
    it = await s.one(c, f"SELECT {_COLS}, payload FROM ws_items WHERE id = :i", i=iid)
    if not it:
        raise WsError(404, "Item not found")
    return it, await s.group_ctx(c, user, it["group_id"], need)


@router.get("/items/{iid}")
async def get_item(iid: int, user=Depends(get_current_user)):
    s = _api.S()
    async with s.engine.connect() as c:
        it, _ = await _item(s, c, user, iid)
    return it


def _safe_name(title: str) -> str:
    # computed outside any f-string: Python < 3.12 forbids backslashes inside f-string expressions
    return re.sub(r"[^\w.-]+", "_", title)[:60]


@router.get("/items/{iid}/download")
async def download_item(iid: int, user=Depends(get_current_user)):
    s = _api.S()
    async with s.engine.connect() as c:
        it, _ = await _item(s, c, user, iid)
        if it["payload"] is not None:
            data = js(it["payload"]).encode()
            name = _safe_name(it["title"]) + ".json"
            return StreamingResponse(iter([data]), media_type="application/json", headers={"Content-Disposition": disposition("attachment", name)})
        blob = await s.scalar(c, "SELECT data FROM ws_item_blobs WHERE item_id = :i", i=iid)
    if blob is None:
        raise WsError(404, "Content not found")
    raw = bytes(blob)

    def gen():
        with gzip.GzipFile(fileobj=io.BytesIO(raw), mode="rb") as g:
            while True:
                b = g.read(1 << 20)
                if not b:
                    break
                yield b
    name = it["filename"] or (_safe_name(it["title"]) + ".txt")
    return StreamingResponse(gen(), media_type="application/octet-stream", headers={"Content-Disposition": disposition("attachment", name), "X-Content-SHA256": it["sha256"] or "", "X-Original-Size": str(it["size_bytes"])})


@router.post("/items/{iid}/imported")
async def mark_imported(iid: int, user=Depends(get_current_user)):
    s = _api.S()
    async with s.tx() as c:
        it, _ = await _item(s, c, user, iid)
        await s.ex(c, "UPDATE ws_items SET imports = imports + 1 WHERE id = :i", i=iid)
        await s.audit(c, user, "item.import", it["group_id"], "item", iid, {"kind": it["kind"]})
    return {"ok": True}


@router.delete("/items/{iid}")
async def delete_item(iid: int, user=Depends(get_current_user)):
    s = _api.S()
    async with s.tx() as c:
        it, ctx = await _item(s, c, user, iid)
        if ctx["rank"] < RANK["Maintainer"] and not (it["created_by"] == user["user_id"] and ctx["rank"] >= RANK["Tester"]):
            raise WsError(403, "Only the person who shared it, or a Maintainer/Admin, can delete this")
        await s.ex(c, "DELETE FROM ws_items WHERE id = :i", i=iid)
        await s.audit(c, user, "item.delete", it["group_id"], "item", iid, {"kind": it["kind"], "title": it["title"]})
        await s.activity(c, user, it["group_id"], "unshared", "item", iid, f"{user['username']} removed \"{it['title']}\" from the library")
    return {"deleted": iid}
