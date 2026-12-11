"""User profile for the Team tab: a display name, job title, short bio and an avatar (emoji + colour), plus read-only account facts and
your activity numbers.  Teammates (people who share at least one group with you) can look at each other's profile; nobody else can."""
from __future__ import annotations

import re
from typing import Optional

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from auth import get_current_user
from . import api as _api
from .store import WsError, is_platform_admin

router = APIRouter(prefix="/api/workspace", route_class=_api._Route)
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
CTRL = re.compile(r"[\x00-\x1f\x7f<>]")


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    display_name: str = Field("", max_length=60)
    job_title: str = Field("", max_length=80)
    bio: str = Field("", max_length=500)
    avatar_emoji: str = Field("", max_length=8)
    avatar_color: str = Field("", max_length=16)

    @field_validator("display_name", "job_title", "bio", "avatar_emoji")
    @classmethod
    def _clean(cls, v: str) -> str:
        if CTRL.search(v.replace("\n", " ")):
            raise ValueError("control characters and < > are not allowed")
        return v

    @field_validator("avatar_color")
    @classmethod
    def _color(cls, v: str) -> str:
        if v and not COLOR.match(v):
            raise ValueError("colour must look like #aabbcc")
        return v


_Q = """
SELECT u.id AS user_id, u.username, u.role, u.created_at, u.last_login,
       COALESCE(p.display_name, '') AS display_name, COALESCE(p.job_title, '') AS job_title, COALESCE(p.bio, '') AS bio,
       COALESCE(p.avatar_emoji, '') AS avatar_emoji, COALESCE(p.avatar_color, '') AS avatar_color,
       COALESCE(CAST(EXTRACT(EPOCH FROM a.updated_at) AS BIGINT), 0) AS avatar_ver
FROM users u LEFT JOIN ws_profiles p ON p.user_id = u.id LEFT JOIN ws_avatars a ON a.user_id = u.id WHERE u.id = :u
"""


async def _stats(s, c, uid: int) -> dict:
    return {
        "groups": await s.scalar(c, "SELECT COUNT(*) FROM ws_members WHERE user_id = :u", u=uid),
        "items_shared": await s.scalar(c, "SELECT COUNT(*) FROM ws_items WHERE created_by = :u", u=uid),
        "open_tasks": await s.scalar(c, "SELECT COUNT(*) FROM ws_tasks WHERE assignee_id = :u AND status <> 'done'", u=uid),
        "chat_messages": await s.scalar(c, "SELECT COUNT(*) FROM ws_chat WHERE author_id = :u", u=uid),
    }


@router.get("/profile")
async def my_profile(user=Depends(get_current_user)):
    s = _api.S()
    async with s.engine.connect() as c:
        row = await s.one(c, _Q, u=user["user_id"])
        if not row:
            raise WsError(404, "User not found")
        groups = await s.all(c, "SELECT g.id, g.name, g.kind, m.role FROM ws_members m JOIN ws_groups g ON g.id = m.group_id WHERE m.user_id = :u ORDER BY g.kind, g.name LIMIT 100", u=user["user_id"])
        return {**row, "stats": await _stats(s, c, user["user_id"]), "groups": groups}


@router.put("/profile")
async def save_profile(body: ProfileIn, user=Depends(get_current_user)):
    s = _api.S()
    async with s.tx() as c:
        await s.ex(c, "INSERT INTO ws_profiles (user_id, display_name, job_title, bio, avatar_emoji, avatar_color, updated_at) VALUES (:u, :d, :t, :b, :e, :col, NOW()) "
                      "ON CONFLICT (user_id) DO UPDATE SET display_name = :d, job_title = :t, bio = :b, avatar_emoji = :e, avatar_color = :col, updated_at = NOW()",
                   u=user["user_id"], d=body.display_name, t=body.job_title, b=body.bio, e=body.avatar_emoji, col=body.avatar_color)
        await s.audit(c, user, "profile.update", None, "user", user["user_id"], {})
        return await s.one(c, _Q, u=user["user_id"])


@router.get("/profiles/{uid}")
async def user_profile(uid: int, user=Depends(get_current_user)):
    """A teammate's profile: only people who share a group with you (platform admins can look up anyone)."""
    s = _api.S()
    async with s.engine.connect() as c:
        if uid != user["user_id"] and not is_platform_admin(user):
            shared = await s.scalar(c, "SELECT EXISTS (SELECT 1 FROM ws_members a JOIN ws_members b ON a.group_id = b.group_id WHERE a.user_id = :me AND b.user_id = :o)", me=user["user_id"], o=uid)
            if not shared:
                raise WsError(404, "Profile not found")
        row = await s.one(c, _Q, u=uid)
        if not row:
            raise WsError(404, "Profile not found")
        row.pop("last_login", None) if uid != user["user_id"] and not is_platform_admin(user) else None
        return {**row, "stats": await _stats(s, c, uid)}


# ------------------------------------------------------------------------------------------------ picture avatar
AVATAR_MAX = 2 * 1024 * 1024           # stored copy: the browser sends a <=320 px resized picture; you may PICK a file up to 30 MB


def sniff_image(b: bytes) -> Optional[str]:
    """Picture type from the first bytes (the Content-Type header is never trusted). SVG is deliberately not accepted."""
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:2] == b"BM":
        return "image/bmp"
    if b[4:8] == b"ftyp" and b[8:12] in (b"avif", b"avis"):
        return "image/avif"
    return None


@router.put("/profile/avatar")
async def put_avatar(request: Request, user=Depends(get_current_user)):
    """Raw request body = the picture. PNG / JPEG / GIF / WebP / BMP / AVIF, up to 2 MB stored (the browser resizes any picture first)."""
    s = _api.S()
    buf, size = bytearray(), 0
    async for ch in request.stream():
        size += len(ch)
        if size > AVATAR_MAX:
            raise WsError(413, "The picture is larger than 2 MB (pick a smaller one; the app resizes it automatically)")
        buf += ch
    if not buf:
        raise WsError(400, "Empty file")
    mime = sniff_image(bytes(buf[:16]))
    if not mime:
        raise WsError(415, "Not a supported picture: use PNG, JPEG, GIF, WebP, BMP or AVIF")
    async with s.tx() as c:
        await s.ex(c, "INSERT INTO ws_avatars (user_id, mime, size_bytes, data, updated_at) VALUES (:u, :m, :n, :d, NOW()) "
                      "ON CONFLICT (user_id) DO UPDATE SET mime = :m, size_bytes = :n, data = :d, updated_at = NOW()",
                   u=user["user_id"], m=mime, n=len(buf), d=bytes(buf))
        await s.audit(c, user, "profile.avatar", None, "user", user["user_id"], {"bytes": len(buf), "mime": mime})
        return await s.one(c, _Q, u=user["user_id"])


@router.delete("/profile/avatar")
async def delete_avatar(user=Depends(get_current_user)):
    s = _api.S()
    async with s.tx() as c:
        await s.ex(c, "DELETE FROM ws_avatars WHERE user_id = :u", u=user["user_id"])
        return await s.one(c, _Q, u=user["user_id"])


@router.get("/profiles/{uid}/avatar")
async def get_avatar(uid: int, user=Depends(get_current_user)):
    """Any signed-in user may see a picture (chat shows it next to messages, also in direct messages with people you share no group with)."""
    s = _api.S()
    async with s.engine.connect() as c:
        row = await s.one(c, "SELECT mime, data FROM ws_avatars WHERE user_id = :u", u=uid)
    if not row:
        raise WsError(404, "No picture")
    return Response(content=bytes(row["data"]), media_type=row["mime"],
                    headers={"Cache-Control": "private, max-age=600", "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": "default-src 'none'; sandbox"})
