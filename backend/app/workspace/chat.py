"""Team chat: a floating chat bubble for every group (and 1:1 messages between people who share a group).

Channels:  g:<group id>   |   d:<low user id>:<high user id>
Message kinds: text | item (a library item card) | task (an assignment) | result (the reply to a task) | system
Delivery: stored in Postgres (history survives restarts), pushed over each user's WebSocket.  With several backends the
push goes through Redis pub/sub (each backend delivers to the users connected to IT), so chat works across slots.
Telegram-style extras: reply to a message, edit / delete your own, react with emoji, pin, search, files (uploaded to the group library, shown as a card).
Limits: 4000 chars, 20 messages / 10 s / user, history pages of 50."""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import io
import json
import re
import logging
import time
from typing import Any, Awaitable, Callable, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from auth import get_current_user
from . import api as _api
from .store import RANK, Store, WsError, disposition, js

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/workspace/chat", route_class=_api._Route)

PUBSUB = "ws:chat:push"
_push_local: Optional[Callable[[int, dict], Awaitable[Any]]] = None
_redis_fn: Callable[[], Any] = lambda: None
_hits: Dict[int, List[float]] = {}


def configure(push_local: Callable[[int, dict], Awaitable[Any]], redis_fn: Callable[[], Any]) -> None:
    global _push_local, _redis_fn
    _push_local, _redis_fn = push_local, redis_fn


async def push(user_ids: List[int], msg: dict) -> None:
    """Deliver to users connected here and (through Redis) to users connected to other backends."""
    r = _redis_fn()
    if r is not None:
        try:
            await r.publish(PUBSUB, json.dumps({"users": user_ids, "msg": msg}, default=str))
            return                                     # our own subscriber delivers to local users too
        except Exception:
            logger.debug("chat publish failed, delivering locally", exc_info=True)
    await _deliver(user_ids, msg)


async def _deliver(user_ids: List[int], msg: dict) -> None:
    if _push_local is None:
        return
    for u in user_ids:
        try:
            await _push_local(int(u), msg)
        except Exception:
            logger.debug("chat push failed", exc_info=True)


async def subscriber() -> None:
    """Supervised background task: Redis pub/sub -> local WebSockets."""
    while True:
        r = _redis_fn()
        if r is None:
            await asyncio.sleep(5)
            continue
        ps = r.pubsub()
        try:
            await ps.subscribe(PUBSUB)
            async for m in ps.listen():
                if m.get("type") != "message":
                    continue
                try:
                    d = json.loads(m["data"])
                    await _deliver(d["users"], d["msg"])
                except Exception:
                    logger.debug("bad chat frame", exc_info=True)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("chat subscriber restarting: %s", e)
            await asyncio.sleep(2)
        finally:
            try:
                await ps.close()
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)


def _rate(uid: int) -> None:
    now = time.monotonic()
    h = [t for t in _hits.get(uid, []) if now - t < 10]
    if len(h) >= 20:
        raise WsError(429, "Slow down: at most 20 messages per 10 seconds")
    h.append(now)
    _hits[uid] = h


def dm_channel(a: int, b: int) -> str:
    lo, hi = sorted((int(a), int(b)))
    return f"d:{lo}:{hi}"


async def _members_of(s: Store, c, channel: str, user: dict) -> List[int]:
    """Authorise the caller for `channel` and return everybody who should receive its messages."""
    if channel.startswith("g:") and channel[2:].isdigit():
        gid = int(channel[2:])
        await s.group_ctx(c, user, gid, "read")
        return [r["user_id"] for r in await s.all(c, "SELECT user_id FROM ws_members WHERE group_id = :g", g=gid)]
    if channel.startswith("d:"):
        try:
            _, lo, hi = channel.split(":")
            lo, hi = int(lo), int(hi)
        except ValueError:
            raise WsError(404, "Channel not found")
        if user["user_id"] not in (lo, hi):
            raise WsError(404, "Channel not found")
        return [lo, hi] if lo != hi else [lo]
    raise WsError(404, "Channel not found")


async def post(s: Store, c, user: dict, channel: str, kind: str, body: str, *, group_id: Optional[int] = None,
               ref_type: Optional[str] = None, ref_id: Optional[int] = None, meta: Optional[dict] = None) -> dict:
    row = await s.one(c, "INSERT INTO ws_chat (channel, group_id, author_id, author_name, kind, body, ref_type, ref_id, meta) "
                         "VALUES (:ch, :g, :u, :un, :k, :b, :rt, :ri, CAST(:m AS JSONB)) RETURNING *",
                      ch=channel, g=group_id, u=user["user_id"], un=user["username"], k=kind, b=body[:4000], rt=ref_type, ri=ref_id, m=js(meta or {}))
    await s.ex(c, "INSERT INTO ws_chat_reads (channel, user_id, last_id) VALUES (:ch, :u, :i) ON CONFLICT (channel, user_id) DO UPDATE SET last_id = GREATEST(ws_chat_reads.last_id, :i)",
               ch=channel, u=user["user_id"], i=row["id"])
    return row


EMOJI = ["👍", "❤️", "😂", "🎉", "🙏", "👀", "✅", "❌", "🔥", "😮", "😢", "🚀"]


class MsgIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    body: str = Field("", max_length=4000)
    item_id: Optional[int] = None
    reply_to: Optional[int] = None


class EditIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    body: str = Field(max_length=4000)


class ReactIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    emoji: str = Field(min_length=1, max_length=16)


async def enrich(s: Store, c, rows: List[dict]) -> List[dict]:
    """Attach reactions ({emoji: [user ids]}) and a short preview of the message each one replies to."""
    if not rows:
        return rows
    ids = [r["id"] for r in rows]
    react: Dict[int, Dict[str, List[int]]] = {}
    for x in await s.all(c, "SELECT message_id, emoji, user_id FROM ws_chat_reactions WHERE message_id = ANY(:ids) ORDER BY created_at", ids=ids):
        react.setdefault(x["message_id"], {}).setdefault(x["emoji"], []).append(x["user_id"])
    rep_ids = sorted({r["reply_to"] for r in rows if r.get("reply_to")})
    prev: Dict[int, dict] = {}
    if rep_ids:
        for x in await s.all(c, "SELECT id, author_name, kind, left(body, 100) AS body, deleted_at, meta FROM ws_chat WHERE id = ANY(:ids)", ids=rep_ids):
            prev[x["id"]] = {"id": x["id"], "author_name": x["author_name"], "kind": x["kind"], "deleted": x["deleted_at"] is not None,
                             "body": "" if x["deleted_at"] else (x["body"] or (x["meta"] or {}).get("title", ""))}
    av: Dict[int, dict] = {}
    for x in await s.all(c, """SELECT u.id, COALESCE(p.avatar_emoji, '') AS emoji, COALESCE(p.avatar_color, '') AS color, COALESCE(p.display_name, '') AS display_name,
                                      COALESCE(CAST(EXTRACT(EPOCH FROM a.updated_at) AS BIGINT), 0) AS ver
                               FROM users u LEFT JOIN ws_profiles p ON p.user_id = u.id LEFT JOIN ws_avatars a ON a.user_id = u.id WHERE u.id = ANY(:ids)""",
                         ids=sorted({r["author_id"] for r in rows if r.get("author_id")})):
        av[x["id"]] = {"emoji": x["emoji"], "color": x["color"], "name": x["display_name"], "ver": x["ver"]}
    for r in rows:
        r["author_avatar"] = av.get(r.get("author_id"))
        r["reactions"] = react.get(r["id"], {})
        r["reply"] = prev.get(r.get("reply_to")) if r.get("reply_to") else None
        if r.get("deleted_at"):
            r["body"], r["meta"] = "", {}
    return rows


async def _message_ctx(s: Store, c, user: dict, mid: int):
    """Load a message and authorise the caller for its channel. Returns (row, recipients, group role or None)."""
    row = await s.one(c, "SELECT * FROM ws_chat WHERE id = :i", i=mid)
    if not row:
        raise WsError(404, "Message not found")
    rcpt = await _members_of(s, c, row["channel"], user)
    role = None
    if row["group_id"] is not None:
        role = (await s.group_ctx(c, user, row["group_id"], "read"))["role"]
    return row, rcpt, role


async def _updated(s: Store, c, mid: int, rcpt: List[int]) -> dict:
    row = (await enrich(s, c, [await s.one(c, "SELECT * FROM ws_chat WHERE id = :i", i=mid)]))[0]
    await push(rcpt, {"type": "ws_chat", "event": "update", "channel": row["channel"], "message": row})
    return row


class DmIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    username: str = Field(min_length=1, max_length=50)


class ChatTaskIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=4000)
    assignee: str = Field(min_length=1, max_length=50)
    priority: Literal["low", "med", "high", "urgent"] = "med"
    due_date: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    item_ids: List[int] = Field(default_factory=list, max_length=10)


class ResultIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    body: str = Field(min_length=1, max_length=4000)
    item_ids: List[int] = Field(default_factory=list, max_length=10)
    status: Literal["doing", "blocked", "review"] = "review"     # "review" = result submitted; only an Admin sets a task to done


async def _announce(s: Store, c, user, channel: str, row: dict, recipients: List[int]) -> None:
    await push(recipients, {"type": "ws_chat", "channel": channel, "message": row})


# ---- files in chats (every channel type: group, user<->admin support group, admins group, direct message) -------------------
_INLINE = {"image/png", "image/jpeg", "image/gif", "image/webp"}      # shown as a picture; everything else is a download card
_NOGZ = _INLINE | {"application/zip", "application/gzip", "application/pdf"}


def _clean_name(n: str) -> str:
    return re.sub(r"[^\w.\- ()]", "_", n.replace("\\", "/").split("/")[-1])[:200] or "file"


class FwdIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: str = Field(min_length=3, max_length=40)


@router.post("/{channel}/upload", status_code=201)
async def upload(channel: str, request: Request, filename: str = Query(..., min_length=1, max_length=200), caption: str = Query("", max_length=4000),
                 reply_to: Optional[int] = Query(None, ge=1), user=Depends(get_current_user)):
    """Send a file into ANY chat you can write in. Raw request body = the file (streamed, size-capped, stored compressed, counted in your storage quota)."""
    from . import library as _lib, quota as _uq
    s = _api.S()
    _rate(user["user_id"])
    async with s.engine.connect() as c:
        await _members_of(s, c, channel, user)
        if channel.startswith("g:"):
            await s.group_ctx(c, user, int(channel[2:]), "comment")
        await _uq.check(s, c, user["user_id"], 1)
    mime = (request.headers.get("content-type") or "application/octet-stream").split(";")[0].strip().lower()
    if not re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", mime):
        mime = "application/octet-stream"
    max_item, size, h = await _lib._max_item(), 0, hashlib.sha256()
    gz = mime not in _NOGZ
    buf = io.BytesIO()
    z = gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=5) if gz else None     # compressed while it streams in: memory = the stored size, not 2-3x
    async for ch in request.stream():
        size += len(ch)
        if size > max_item:
            raise WsError(413, f"File is larger than {max_item // 2**20} MB")
        h.update(ch)
        (z.write(ch) if z else buf.write(ch))
    if z:
        z.close()
    if size == 0:
        raise WsError(400, "Empty file")
    data = buf.getvalue()
    name = _clean_name(filename)
    async with s.tx() as c:
        rcpt = await _members_of(s, c, channel, user)
        gid = int(channel[2:]) if channel.startswith("g:") else None
        await _uq.check(s, c, user["user_id"], len(data))
        if reply_to is not None and not await s.one(c, "SELECT 1 AS x FROM ws_chat WHERE id = :i AND channel = :ch", i=reply_to, ch=channel):
            raise WsError(404, "The message you are replying to is not in this chat")
        f = await s.one(c, "INSERT INTO ws_chat_files (channel, uploader_id, name, mime, size_bytes, stored_bytes, gz, sha256, data) "
                           "VALUES (:ch, :u, :n, :m, :sz, :st, :gz, :h, :d) RETURNING id", ch=channel, u=user["user_id"], n=name, m=mime, sz=size, st=len(data), gz=gz, h=h.hexdigest(), d=data)
        meta = {"file": {"id": f["id"], "name": name, "mime": mime, "size": size, "image": mime in _INLINE}}
        row = await post(s, c, user, channel, "text", caption, group_id=gid, meta=meta)
        if reply_to is not None:
            await s.ex(c, "UPDATE ws_chat SET reply_to = :r WHERE id = :i", r=reply_to, i=row["id"])
            row["reply_to"] = reply_to
        row = (await enrich(s, c, [row]))[0]
    await _announce(s, None, user, channel, row, rcpt)
    return row


@router.get("/file/{fid}")
async def get_file(fid: int, inline: bool = Query(False), user=Depends(get_current_user)):
    s = _api.S()
    async with s.engine.connect() as c:
        f = await s.one(c, "SELECT id, channel, name, mime, gz, sha256, size_bytes FROM ws_chat_files WHERE id = :i", i=fid)
        if not f:
            raise WsError(404, "File not found")
        await _members_of(s, c, f["channel"], user)
        blob = await s.scalar(c, "SELECT data FROM ws_chat_files WHERE id = :i", i=fid)
    data = gzip.decompress(bytes(blob)) if f["gz"] else bytes(blob)
    as_image = inline and f["mime"] in _INLINE
    hdr = {"Content-Disposition": disposition("inline" if as_image else "attachment", f["name"]), "X-Content-Type-Options": "nosniff",
           "Content-Security-Policy": "sandbox", "X-Content-SHA256": f["sha256"] or "", "Cache-Control": "private, max-age=3600"}
    return Response(content=data, media_type=f["mime"] if as_image else "application/octet-stream", headers=hdr)


@router.post("/msg/{mid}/forward", status_code=201)
async def forward(mid: int, body: FwdIn, user=Depends(get_current_user)):
    """Forward a message (text, library card or file) to another chat you can write in; shown as 'Forwarded from <name>'."""
    s = _api.S()
    _rate(user["user_id"])
    async with s.tx() as c:
        src, _, _ = await _message_ctx(s, c, user, mid)
        if src["deleted_at"] or src["kind"] not in ("text", "item"):
            raise WsError(400, "This message cannot be forwarded")
        rcpt = await _members_of(s, c, body.channel, user)
        gid = int(body.channel[2:]) if body.channel.startswith("g:") else None
        if gid is not None:
            await s.group_ctx(c, user, gid, "comment")
        meta = dict(src["meta"] or {})
        meta["fwd"] = {"from": src["author_name"], "id": src["id"]}
        ref_type, ref_id, kind = None, None, src["kind"]
        if kind == "item":
            if gid is None or src["group_id"] != gid:     # a library card only means something inside its own group
                kind, meta = "text", {"fwd": meta["fwd"]}
            else:
                ref_type, ref_id = src["ref_type"], src["ref_id"]
        if meta.get("file"):                               # copy the file row: the forwarded copy must outlive the original
            from . import quota as _uq
            old = meta["file"]
            f = await s.one(c, "SELECT * FROM ws_chat_files WHERE id = :i", i=old["id"])
            if not f:
                raise WsError(404, "The file is no longer available")
            await _uq.check(s, c, user["user_id"], int(f["stored_bytes"]))
            nf = await s.one(c, "INSERT INTO ws_chat_files (channel, uploader_id, name, mime, size_bytes, stored_bytes, gz, sha256, data) "
                                "SELECT :ch, :u, name, mime, size_bytes, stored_bytes, gz, sha256, data FROM ws_chat_files WHERE id = :i RETURNING id", ch=body.channel, u=user["user_id"], i=old["id"])
            meta["file"] = {**old, "id": nf["id"]}
        row = await post(s, c, user, body.channel, kind, src["body"], group_id=gid, ref_type=ref_type, ref_id=ref_id, meta=meta)
        row = (await enrich(s, c, [row]))[0]
    await _announce(s, None, user, body.channel, row, rcpt)
    return row


@router.get("/channels")
async def channels(user=Depends(get_current_user)):
    s = _api.S()
    uid = user["user_id"]
    async with s.engine.connect() as c:
        groups = await s.all(c, """
            SELECT g.id, g.name, m.role,
                   (SELECT COUNT(*) FROM ws_chat x WHERE x.channel = 'g:' || g.id AND x.id > COALESCE(r.last_id, 0) AND x.author_id <> :u) AS unread,
                   (SELECT row_to_json(l) FROM (SELECT id, author_name, kind, left(body, 120) AS body, created_at FROM ws_chat WHERE channel = 'g:' || g.id ORDER BY id DESC LIMIT 1) l) AS last
            FROM ws_groups g JOIN ws_members m ON m.group_id = g.id AND m.user_id = :u
            LEFT JOIN ws_chat_reads r ON r.channel = 'g:' || g.id AND r.user_id = :u ORDER BY g.name""", u=uid)
        dms = await s.all(c, """
            SELECT ch.channel,
                   (SELECT COUNT(*) FROM ws_chat x WHERE x.channel = ch.channel AND x.id > COALESCE(r.last_id, 0) AND x.author_id <> :u) AS unread,
                   (SELECT row_to_json(l) FROM (SELECT id, author_name, kind, left(body, 120) AS body, created_at FROM ws_chat WHERE channel = ch.channel ORDER BY id DESC LIMIT 1) l) AS last
            FROM (SELECT DISTINCT channel FROM ws_chat WHERE channel LIKE 'd:%' AND (channel LIKE :a OR channel LIKE :b)) ch
            LEFT JOIN ws_chat_reads r ON r.channel = ch.channel AND r.user_id = :u""", u=uid, a=f"d:{uid}:%", b=f"d:%:{uid}")
        for d in dms:
            _, lo, hi = d["channel"].split(":")
            other = int(hi) if int(lo) == uid else int(lo)
            d["with_id"] = other
            d["with_name"] = await s.scalar(c, "SELECT username FROM users WHERE id = :i", i=other)
    return {"groups": groups, "dms": dms, "unread": sum(g["unread"] for g in groups) + sum(d["unread"] for d in dms)}


@router.get("/unread")
async def unread(user=Depends(get_current_user)):
    s = _api.S()
    uid = user["user_id"]
    async with s.engine.connect() as c:
        n = await s.scalar(c, """
            SELECT COUNT(*) FROM ws_chat x
            LEFT JOIN ws_chat_reads r ON r.channel = x.channel AND r.user_id = :u
            WHERE x.author_id <> :u AND x.id > COALESCE(r.last_id, 0)
              AND ((x.group_id IS NOT NULL AND EXISTS (SELECT 1 FROM ws_members m WHERE m.group_id = x.group_id AND m.user_id = :u))
                   OR (x.channel LIKE 'd:%' AND (x.channel LIKE :a OR x.channel LIKE :b)))""", u=uid, a=f"d:{uid}:%", b=f"d:%:{uid}")
    return {"unread": n}


@router.get("/{channel}/messages")
async def messages(channel: str, before: Optional[int] = Query(None, ge=1), limit: int = Query(50, ge=1, le=100), user=Depends(get_current_user)):
    s = _api.S()
    async with s.engine.connect() as c:
        await _members_of(s, c, channel, user)
        rows = await s.all(c, "SELECT * FROM ws_chat WHERE channel = :ch AND (CAST(:b AS BIGINT) IS NULL OR id < :b) AND NOT EXISTS (SELECT 1 FROM ws_chat_hidden h WHERE h.message_id = ws_chat.id AND h.user_id = :me) ORDER BY id DESC LIMIT :l", ch=channel, b=before, l=limit, me=user["user_id"])
        rows.reverse()
        await enrich(s, c, rows)
    return {"items": rows, "has_more": len(rows) == limit}


@router.get("/{channel}/pinned")
async def pinned(channel: str, user=Depends(get_current_user)):
    s = _api.S()
    async with s.engine.connect() as c:
        await _members_of(s, c, channel, user)
        rows = await s.all(c, "SELECT * FROM ws_chat WHERE channel = :ch AND pinned_at IS NOT NULL AND deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM ws_chat_hidden h WHERE h.message_id = ws_chat.id AND h.user_id = :me) ORDER BY pinned_at DESC LIMIT 20", ch=channel, me=user["user_id"])
        await enrich(s, c, rows)
    return {"items": rows}


@router.get("/{channel}/search")
async def search(channel: str, q: str = Query(..., min_length=2, max_length=100), user=Depends(get_current_user)):
    s = _api.S()
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    async with s.engine.connect() as c:
        await _members_of(s, c, channel, user)
        rows = await s.all(c, "SELECT * FROM ws_chat WHERE channel = :ch AND deleted_at IS NULL AND (body ILIKE :l OR meta->>'title' ILIKE :l) AND NOT EXISTS (SELECT 1 FROM ws_chat_hidden h WHERE h.message_id = ws_chat.id AND h.user_id = :me) ORDER BY id DESC LIMIT 40", ch=channel, l=like, me=user["user_id"])
        await enrich(s, c, rows)
    return {"items": rows}


@router.post("/{channel}/messages", status_code=201)
async def send(channel: str, body: MsgIn, user=Depends(get_current_user)):
    s = _api.S()
    if not body.body and body.item_id is None:
        raise WsError(400, "Empty message")
    _rate(user["user_id"])
    async with s.tx() as c:
        rcpt = await _members_of(s, c, channel, user)
        gid = int(channel[2:]) if channel.startswith("g:") else None
        if gid is not None:
            await s.group_ctx(c, user, gid, "comment")          # Viewers can read but not write
        kind, rt, ri, meta = "text", None, None, {}
        if body.item_id is not None:
            it = await s.one(c, "SELECT id, group_id, kind, title, size_bytes FROM ws_items WHERE id = :i", i=body.item_id)
            if not it or (gid is not None and it["group_id"] != gid):
                raise WsError(404, "Item not found in this group")
            if gid is None:
                await s.group_ctx(c, user, it["group_id"], "read")
            kind, rt, ri, meta = "item", "item", it["id"], {"item_kind": it["kind"], "title": it["title"], "size": it["size_bytes"]}
        if body.reply_to is not None:
            if not await s.one(c, "SELECT 1 AS x FROM ws_chat WHERE id = :i AND channel = :ch", i=body.reply_to, ch=channel):
                raise WsError(404, "The message you are replying to is not in this chat")
        row = await post(s, c, user, channel, kind, body.body, group_id=gid, ref_type=rt, ref_id=ri, meta=meta)
        if body.reply_to is not None:
            await s.ex(c, "UPDATE ws_chat SET reply_to = :r WHERE id = :i", r=body.reply_to, i=row["id"])
            row["reply_to"] = body.reply_to
        row = (await enrich(s, c, [row]))[0]
    await _announce(s, None, user, channel, row, rcpt)
    return row


@router.patch("/msg/{mid}")
async def edit_message(mid: int, body: EditIn, user=Depends(get_current_user)):
    """Edit your own text message (or the caption of a file / item card). Shown as 'edited'."""
    s = _api.S()
    async with s.tx() as c:
        row, rcpt, _ = await _message_ctx(s, c, user, mid)
        if row["author_id"] != user["user_id"]:
            raise WsError(403, "You can only edit your own messages")
        if row["deleted_at"] or row["kind"] not in ("text", "item"):
            raise WsError(400, "This message cannot be edited")
        if not body.body and row["kind"] == "text":
            raise WsError(400, "A message cannot be empty (delete it instead)")
        await s.ex(c, "UPDATE ws_chat SET body = :b, edited_at = NOW() WHERE id = :i", b=body.body, i=mid)
        out = await _updated(s, c, mid, rcpt)
    return out


@router.delete("/msg/{mid}")
async def delete_message(mid: int, scope: str = Query("all", pattern="^(all|me)$"), user=Depends(get_current_user)):
    """scope=all (Telegram's "Delete for everyone"): the author, or a Maintainer / Admin of the group. The text is removed; a placeholder stays.
    scope=me ("Delete for me"): hides the message from YOUR view only; any member may do it to any message, nobody else is affected."""
    s = _api.S()
    async with s.tx() as c:
        row, rcpt, role = await _message_ctx(s, c, user, mid)
        if scope == "me":
            await s.ex(c, "INSERT INTO ws_chat_hidden (user_id, message_id) VALUES (:u, :m) ON CONFLICT DO NOTHING", u=user["user_id"], m=mid)
            return {"id": mid, "hidden": True, "channel": row["channel"]}
        if row["author_id"] != user["user_id"]:
            if row["group_id"] is None:
                raise WsError(403, "You can only delete your own messages")
            await s.group_ctx(c, user, row["group_id"], "manage")
        if row["kind"] in ("task", "result"):
            raise WsError(400, "Tasks and their results are part of the task history: close the task instead (or use Delete for me)")
        fid = ((row["meta"] or {}).get("file") or {}).get("id")
        if fid:
            await s.ex(c, "DELETE FROM ws_chat_files WHERE id = :i", i=fid)       # frees the sender's storage
        await s.ex(c, "UPDATE ws_chat SET body = '', meta = '{}'::jsonb, ref_type = NULL, ref_id = NULL, deleted_at = NOW(), pinned_at = NULL WHERE id = :i", i=mid)
        await s.ex(c, "DELETE FROM ws_chat_reactions WHERE message_id = :i", i=mid)
        out = await _updated(s, c, mid, rcpt)
    return out


@router.post("/msg/{mid}/react")
async def react(mid: int, body: ReactIn, user=Depends(get_current_user)):
    """Toggle your reaction. A small fixed set keeps the picker simple and the data bounded."""
    if body.emoji not in EMOJI:
        raise WsError(400, "Pick one of the offered reactions")
    s = _api.S()
    async with s.tx() as c:
        row, rcpt, _ = await _message_ctx(s, c, user, mid)
        if row["deleted_at"]:
            raise WsError(400, "This message was deleted")
        had = await s.one(c, "SELECT 1 AS x FROM ws_chat_reactions WHERE message_id = :i AND user_id = :u AND emoji = :e", i=mid, u=user["user_id"], e=body.emoji)
        if had:
            await s.ex(c, "DELETE FROM ws_chat_reactions WHERE message_id = :i AND user_id = :u AND emoji = :e", i=mid, u=user["user_id"], e=body.emoji)
        else:
            await s.ex(c, "INSERT INTO ws_chat_reactions (message_id, user_id, emoji) VALUES (:i, :u, :e)", i=mid, u=user["user_id"], e=body.emoji)
        out = await _updated(s, c, mid, rcpt)
    return out


@router.post("/msg/{mid}/pin")
async def pin(mid: int, user=Depends(get_current_user)):
    """Pin / unpin. In a group: Maintainer or Admin. In a direct chat: either person."""
    s = _api.S()
    async with s.tx() as c:
        row, rcpt, _ = await _message_ctx(s, c, user, mid)
        if row["deleted_at"]:
            raise WsError(400, "This message was deleted")
        if row["group_id"] is not None:
            await s.group_ctx(c, user, row["group_id"], "manage")
        await s.ex(c, "UPDATE ws_chat SET pinned_at = CASE WHEN pinned_at IS NULL THEN NOW() ELSE NULL END WHERE id = :i", i=mid)
        out = await _updated(s, c, mid, rcpt)
    return out


@router.post("/{channel}/read")
async def mark_read(channel: str, last_id: int = Query(..., ge=0), user=Depends(get_current_user)):
    s = _api.S()
    async with s.tx() as c:
        await _members_of(s, c, channel, user)
        await s.ex(c, "INSERT INTO ws_chat_reads (channel, user_id, last_id) VALUES (:ch, :u, :i) ON CONFLICT (channel, user_id) DO UPDATE SET last_id = GREATEST(ws_chat_reads.last_id, :i)", ch=channel, u=user["user_id"], i=last_id)
    return {"ok": True}


@router.post("/dm")
async def open_dm(body: DmIn, user=Depends(get_current_user)):
    """Direct message with any other active user (found with the username search); the channel is created on the first message."""
    s = _api.S()
    async with s.engine.connect() as c:
        other = await s.lookup_user(c, body.username)
        if not other or other["user_id"] == user["user_id"]:
            raise WsError(404, "User not found")
        if not await s.scalar(c, "SELECT COALESCE(is_active, TRUE) FROM users WHERE id = :i", i=other["user_id"]):
            raise WsError(404, "User not found")
    return {"channel": dm_channel(user["user_id"], other["user_id"]), "with_id": other["user_id"], "with_name": other["username"]}


@router.get("/g/{gid}/members")
async def chat_members(gid: int, user=Depends(get_current_user)):
    s = _api.S()
    async with s.engine.connect() as c:
        await s.group_ctx(c, user, gid, "read")
        return {"items": await s.all(c, "SELECT user_id, username, role FROM ws_members WHERE group_id = :g ORDER BY username", g=gid)}


@router.post("/g/{gid}/task", status_code=201)
async def chat_task(gid: int, body: ChatTaskIn, user=Depends(get_current_user)):
    """Send a task to someone from the chat: creates a normal Workspace task (assignee notified) and posts a task card."""
    s = _api.S()
    _rate(user["user_id"])
    channel = f"g:{gid}"
    async with s.tx() as c:
        await s.group_ctx(c, user, gid, "admin")          # only group Admins / platform admins assign tasks
        asg = await s.one(c, "SELECT user_id, username FROM ws_members WHERE group_id = :g AND lower(username) = lower(:u)", g=gid, u=body.assignee)
        if not asg:
            raise WsError(400, "The assignee must be a member of this group")
        ev = []
        for iid in body.item_ids:
            it = await s.one(c, "SELECT id, title, kind FROM ws_items WHERE id = :i AND group_id = :g", i=iid, g=gid)
            if not it:
                raise WsError(404, f"Item {iid} is not in this group")
            ev.append({"type": "item", "id": it["id"], "title": it["title"], "kind": it["kind"]})
        t = await s.one(c, "INSERT INTO ws_tasks (group_id, title, description, assignee_id, assignee_name, priority, status, due_date, evidence, created_by, created_by_name) "
                           "VALUES (:g, :ti, :d, :a, :an, :p, 'todo', CAST(:due AS DATE), CAST(:ev AS JSONB), :u, :un) RETURNING *",
                        g=gid, ti=body.title, d=body.description, a=asg["user_id"], an=asg["username"], p=body.priority, due=body.due_date, ev=js(ev), u=user["user_id"], un=user["username"])
        await s.notify(c, user, {asg["user_id"]}, "assignment", gid, "task", t["id"], f"{user['username']} assigned you task \"{body.title}\"")
        await s.audit(c, user, "task.create", gid, "task", t["id"], {"title": body.title, "assignee": asg["username"], "via": "chat"})
        await s.activity(c, user, gid, "task_created", "task", t["id"], f"{user['username']} created task \"{body.title}\" for {asg['username']}")
        row = await post(s, c, user, channel, "task", body.title, group_id=gid, ref_type="task", ref_id=t["id"],
                         meta={"assignee": asg["username"], "assignee_id": asg["user_id"], "priority": body.priority, "due": body.due_date, "description": body.description[:500], "items": ev, "status": "todo"})
        rcpt = [r["user_id"] for r in await s.all(c, "SELECT user_id FROM ws_members WHERE group_id = :g", g=gid)]
    await _announce(s, None, user, channel, row, rcpt)
    return {"task": t, "message": row}


@router.post("/task/{kid}/result", status_code=201)
async def task_result(kid: int, body: ResultIn, user=Depends(get_current_user)):
    """Reply to a task with a result (text + library items). The assignee, the creator and Maintainers may answer."""
    s = _api.S()
    _rate(user["user_id"])
    async with s.tx() as c:
        t = await s.one(c, "SELECT * FROM ws_tasks WHERE id = :i", i=kid)
        if not t:
            raise WsError(404, "Task not found")
        ctx = await s.group_ctx(c, user, t["group_id"], "comment")
        if user["user_id"] != t["assignee_id"] and ctx["rank"] < RANK["Admin"]:
            raise WsError(403, "Only the assignee or a group Admin can answer this task")
        if t["status"] == "done":
            raise WsError(409, "This task is already done")
        ev = list(t["evidence"] or [])
        for iid in body.item_ids:
            it = await s.one(c, "SELECT id, title, kind FROM ws_items WHERE id = :i AND group_id = :g", i=iid, g=t["group_id"])
            if not it:
                raise WsError(404, f"Item {iid} is not in this group")
            ev.append({"type": "item", "id": it["id"], "title": it["title"], "kind": it["kind"], "by": user["username"]})
        await s.ex(c, "UPDATE ws_tasks SET status = :s, evidence = CAST(:ev AS JSONB), result_note = CASE WHEN CAST(:rv AS BOOLEAN) THEN :nb ELSE result_note END, submitted_at = CASE WHEN CAST(:rv AS BOOLEAN) THEN NOW() ELSE submitted_at END, submitted_by = CASE WHEN CAST(:rv AS BOOLEAN) THEN CAST(:uid AS INTEGER) ELSE submitted_by END, updated_at = NOW() WHERE id = :i", s=body.status, rv=(body.status == 'review'), uid=user["user_id"], nb=body.body, ev=js(ev), i=kid)
        await s.ex(c, "INSERT INTO ws_comments (group_id, task_id, author_id, author_name, body) VALUES (:g, :t, :u, :un, :b)", g=t["group_id"], t=kid, u=user["user_id"], un=user["username"], b=body.body)
        await s.notify(c, user, {t["created_by"], t["assignee_id"]}, "task", t["group_id"], "task", kid, f"{user['username']} replied to task \"{t['title']}\" ({body.status})")
        await s.audit(c, user, "task.result", t["group_id"], "task", kid, {"status": body.status, "items": body.item_ids})
        await s.activity(c, user, t["group_id"], "task_result", "task", kid, f"{user['username']} answered task \"{t['title']}\" ({body.status})")
        row = await post(s, c, user, f"g:{t['group_id']}", "result", body.body, group_id=t["group_id"], ref_type="task", ref_id=kid,
                         meta={"task_title": t["title"], "status": body.status, "items": [e for e in ev if e.get("by") == user["username"]][-10:]})
        rcpt = [r["user_id"] for r in await s.all(c, "SELECT user_id FROM ws_members WHERE group_id = :g", g=t["group_id"])]
    await _announce(s, None, user, f"g:{t['group_id']}", row, rcpt)
    return row
