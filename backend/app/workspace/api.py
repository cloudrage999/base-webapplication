"""HTTP API of Team Workspace (/api/workspace/...).  Available to every logged-in user; what a user can see or do
is decided here, per group, by the member's role:

    Viewer      read everything in the group
    Analyst     + comment, open threads, create/edit own tasks (and tasks assigned to them)
    Tester      + share their own items with the group
    Maintainer  + manage group content (any share/thread/comment/task)
    Admin       + manage the group and its members (platform admins act as Admin in every group)

Group non-members get 404 for everything in a group.  Every mutation writes an immutable audit row."""
from __future__ import annotations

import datetime as dt
import logging
import math
import re
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from auth import get_current_user
from .store import RANK, ROLES, Store, WsError, is_platform_admin, js

logger = logging.getLogger(__name__)

Role = Literal["Viewer", "Analyst", "Tester", "Maintainer", "Admin"]
Priority = Literal["low", "med", "high", "urgent"]
TStatus = Literal["todo", "doing", "blocked", "review", "done"]
ItemType = Literal["orders_file", "scenario", "run", "comparison", "config"]
Perm = Literal["view", "comment", "edit"]
TargetType = Literal["scenario", "run", "comparison", "time_range", "generic"]

REF_RE = re.compile(r"^[A-Za-z0-9_.:,\-]{1,120}$")
MAX_MEMBERS = 500
MAX_GROUPS = 500
MAX_GROUPS_PER_USER = 30
MAX_TASKS_PER_GROUP = 5000
MAX_COMMENTS_PER_THREAD = 2000


class _Route(APIRoute):
    def get_route_handler(self):
        orig = super().get_route_handler()

        async def handler(request):
            if _store is None:
                from . import wiring
                await wiring.ensure_ready()      # database was not ready at startup: retry now (throttled)
            try:
                return await orig(request)
            except WsError as e:
                raise HTTPException(e.status, e.detail)
        return handler


router = APIRouter(prefix="/api/workspace", route_class=_Route)
_store: Optional[Store] = None


def init(store: Store) -> None:
    global _store
    _store = store


def S() -> Store:
    if _store is None:
        from . import wiring
        why = f" -- {wiring.last_error}" if wiring.last_error else ""
        raise HTTPException(503, "Team Workspace is not available: its database tables could not be prepared" + why + ". It retries automatically; check the database if this persists.")
    return _store


def Page(default: int = 50):
    return Query(default, ge=1, le=200)


def _page(items, total, limit, offset):
    return {"items": items, "total": total, "limit": limit, "offset": offset}


# ------------------------------------------------------------------------------------------------ models
class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _ref(v: Optional[str]) -> Optional[str]:
    if v is not None and not REF_RE.match(v):
        raise ValueError("reference may only contain letters, digits and _ . : , -  (max 120)")
    return v


class MemberIn(_In):
    username: str = Field(min_length=1, max_length=50)
    role: Role = "Viewer"


class GroupIn(_In):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field("", max_length=1000)
    members: List[MemberIn] = Field(default_factory=list, max_length=100)


class GroupPatch(_In):
    name: Optional[str] = Field(None, min_length=2, max_length=80)
    description: Optional[str] = Field(None, max_length=1000)


class RolePatch(_In):
    role: Role


class ShareIn(_In):
    item_type: ItemType
    item_ref: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=200)
    permission: Perm = "view"

    @field_validator("item_ref")
    @classmethod
    def _chk(cls, v):
        return _ref(v)


class SharePatch(_In):
    permission: Optional[Perm] = None
    title: Optional[str] = Field(None, min_length=1, max_length=200)


class ThreadIn(_In):
    title: str = Field(min_length=1, max_length=200)
    target_type: TargetType = "generic"
    target_ref: Optional[str] = Field(None, max_length=120)
    t_from_s: Optional[float] = None
    t_to_s: Optional[float] = None
    body: str = Field("", max_length=4000)

    @model_validator(mode="after")
    def _v(self):
        _ref(self.target_ref)
        if self.target_type != "generic" and not self.target_ref:
            raise ValueError("target_ref is required for this target type")
        if self.target_type == "time_range":
            _time_range(self.t_from_s, self.t_to_s)
        elif self.t_from_s is not None or self.t_to_s is not None:
            raise ValueError("t_from_s/t_to_s only apply to time_range targets")
        return self


class CommentIn(_In):
    body: str = Field(min_length=1, max_length=4000)
    parent_id: Optional[int] = Field(None, ge=1)


def _time_range(a, b):
    if a is None or b is None or not (math.isfinite(a) and math.isfinite(b)):
        raise ValueError("t_from_s and t_to_s are required")
    if a < 0 or b > 10_000_000 or a > b:
        raise ValueError("time range must satisfy 0 <= t_from_s <= t_to_s <= 10000000")


class EvidenceIn(_In):
    type: Literal["run", "time_range", "comparison", "scenario", "asset"]       # asset = an item shared in the group's library
    ref: str = Field(min_length=1, max_length=120)
    t_from_s: Optional[float] = None
    t_to_s: Optional[float] = None
    label: str = Field("", max_length=120)

    @model_validator(mode="after")
    def _v(self):
        _ref(self.ref)
        if self.type == "time_range":
            _time_range(self.t_from_s, self.t_to_s)
        elif self.t_from_s is not None or self.t_to_s is not None:
            raise ValueError("t_from_s/t_to_s only apply to time_range evidence")
        return self


class TaskIn(_In):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=5000)
    assignee_id: Optional[int] = None
    priority: Priority = "med"
    status: TStatus = "todo"
    due_date: Optional[dt.date] = None
    evidence: List[EvidenceIn] = Field(default_factory=list, max_length=10)


class TaskPatch(_In):
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = Field(None, max_length=5000)
    assignee_id: Optional[int] = None
    priority: Optional[Priority] = None
    status: Optional[TStatus] = None
    due_date: Optional[dt.date] = None
    evidence: Optional[List[EvidenceIn]] = Field(None, max_length=10)


class ReadIn(_In):
    ids: List[int] = Field(default_factory=list, max_length=200)
    all: bool = False


# ------------------------------------------------------------------------------------------------ helpers
async def _scope(s: Store, c, user, group_id: Optional[int]) -> List[int]:
    """Groups a list endpoint may look at: one group (membership checked) or all the caller belongs to."""
    if group_id is not None:
        await s.group_ctx(c, user, group_id)
        return [group_id]
    return [r["group_id"] for r in await s.all(c, "SELECT group_id FROM ws_members WHERE user_id = :u", u=user["user_id"])]


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


async def _member(s: Store, c, gid: int, uid: int) -> dict:
    m = await s.one(c, "SELECT user_id, username, role FROM ws_members WHERE group_id = :g AND user_id = :u", g=gid, u=uid)
    if not m:
        raise WsError(400, "That user is not a member of this group")
    return m


async def _assignee(s: Store, c, user: dict, gid: int, uid: int) -> dict:
    """Who a task goes to (demand 4). A group Admin (or platform admin) may assign ANY active user: someone not yet in the group is added
    to it as an Analyst -- the lowest role that can work on a task -- so they can see and update it. Only Admins reach this function."""
    m = await s.one(c, "SELECT user_id, username, role FROM ws_members WHERE group_id = :g AND user_id = :u", g=gid, u=uid)
    if m:
        return m
    u = await s.one(c, "SELECT id AS user_id, username FROM users WHERE id = :u AND COALESCE(is_active, TRUE)", u=uid)
    if not u:
        raise WsError(400, "That user does not exist or is disabled")
    if await s.scalar(c, "SELECT COUNT(*) FROM ws_members WHERE group_id = :g", g=gid) >= MAX_MEMBERS:
        raise WsError(409, "Member limit reached for this group")
    await s.ex(c, "INSERT INTO ws_members (group_id, user_id, username, role, added_by) VALUES (:g, :u, :n, 'Analyst', :a) ON CONFLICT DO NOTHING",
               g=gid, u=u["user_id"], n=u["username"], a=user["user_id"])
    await s.audit(c, user, "member.add", gid, "user", u["user_id"], {"username": u["username"], "role": "Analyst", "reason": "task assignment"})
    await s.notify(c, user, {u["user_id"]}, "membership", gid, "group", gid, f"{user['username']} added you to a group to assign you a task")
    return {**u, "role": "Analyst"}


async def _other_admins(s: Store, c, gid: int, uid: int) -> int:
    return await s.scalar(c, "SELECT COUNT(*) FROM ws_members WHERE group_id = :g AND role = 'Admin' AND user_id <> :u", g=gid, u=uid)


async def _verify_owner(s: Store, c, user: dict, item_type: str, ref: str) -> None:
    """Share only what you own.  Scenarios, runs, comparisons and configs live in Postgres and are checked;
    orders files are client-side files nothing here can verify (only the title is stored, never the content)."""
    if is_platform_admin(user) or item_type == "orders_file":
        return
    uid = user["user_id"]

    async def has(t):
        return await s.scalar(c, "SELECT to_regclass(:t) IS NOT NULL", t=t)

    async def owner(sql, **p):
        r = await s.scalar(c, sql, **p)
        if r is None:
            raise WsError(404, "Item not found")
        if r != uid:
            raise WsError(403, "You can only share items you own")
    if item_type == "scenario" and ref.isdigit() and await has("scn_scenarios"):
        await owner("SELECT owner_id FROM scn_scenarios WHERE id = :i", i=int(ref))
    elif item_type == "run" and await has("scn_runs"):
        await owner("SELECT user_id FROM scn_runs WHERE id = :i", i=ref)
    elif item_type == "comparison" and await has("scn_runs"):
        ids = [x for x in ref.split(",") if x]
        if not 2 <= len(ids) <= 5:
            raise WsError(400, "A comparison reference is 2 to 5 run ids separated by commas")
        for i in ids:
            await owner("SELECT user_id FROM scn_runs WHERE id = :i", i=i)
    elif item_type == "config" and ref.isdigit() and await has("hub_configs"):
        await owner("SELECT user_id FROM hub_configs WHERE id = :i", i=int(ref))


async def _comment(s: Store, c, user, ctx, *, thread=None, task=None, body: str, parent_id: Optional[int]) -> dict:
    gid = ctx["group"]["id"]
    if parent_id is not None:
        p = await s.one(c, "SELECT id FROM ws_comments WHERE id = :i AND thread_id IS NOT DISTINCT FROM CAST(:t AS INTEGER) AND task_id IS NOT DISTINCT FROM CAST(:k AS INTEGER)", i=parent_id, t=thread and thread["id"], k=task and task["id"])
        if not p:
            raise WsError(400, "parent_id is not a comment of this discussion")
    n = await s.scalar(c, "SELECT COUNT(*) FROM ws_comments WHERE thread_id IS NOT DISTINCT FROM CAST(:t AS INTEGER) AND task_id IS NOT DISTINCT FROM CAST(:k AS INTEGER)", t=thread and thread["id"], k=task and task["id"])
    if n >= MAX_COMMENTS_PER_THREAD:
        raise WsError(409, "This discussion has reached its comment limit")
    mentions = await s.resolve_mentions(c, gid, body)
    row = await s.one(c, "INSERT INTO ws_comments (group_id, thread_id, task_id, parent_id, author_id, author_name, body, mentions) "
                         "VALUES (:g, :t, :k, :p, :a, :n, :b, CAST(:m AS JSONB)) RETURNING *",
                      g=gid, t=thread and thread["id"], k=task and task["id"], p=parent_id, a=user["user_id"], n=user["username"], b=body,
                      m=js([{"user_id": m["user_id"], "username": m["username"]} for m in mentions]))
    what, ref_type, ref = (f"thread \"{thread['title']}\"", "thread", thread["id"]) if thread else (f"task \"{task['title']}\"", "task", task["id"])
    mentioned = {m["user_id"] for m in mentions}
    await s.notify(c, user, mentioned, "mention", gid, ref_type, ref, f"{user['username']} mentioned you in {what}")
    owners = {thread["created_by"]} if thread else {task["created_by"], task["assignee_id"]}
    await s.notify(c, user, owners - mentioned, "comment", gid, ref_type, ref, f"{user['username']} commented on {what}")
    if thread:
        await s.ex(c, "UPDATE ws_threads SET updated_at = NOW() WHERE id = :i", i=thread["id"])
    else:
        await s.ex(c, "UPDATE ws_tasks SET updated_at = NOW() WHERE id = :i", i=task["id"])
    await s.audit(c, user, "comment.create", gid, ref_type, ref, {"comment_id": row["id"], "mentions": [m["username"] for m in mentions], "length": len(body)})
    await s.activity(c, user, gid, "commented", ref_type, ref, f"{user['username']} commented on {what}")
    return row


# ------------------------------------------------------------------------------------------------ status / overview
@router.get("/status")
async def status(user=Depends(get_current_user)):
    return {"ok": True, "user_id": user["user_id"], "username": user["username"], "platform_admin": is_platform_admin(user),
            "can_create_groups": True, "can_list_users": True, "roles": ROLES}


@router.get("/overview")
async def overview(user=Depends(get_current_user)):
    s = S()
    async with s.engine.connect() as c:
        gids = await _scope(s, c, user, None)
        mine = await s.one(c, "SELECT COUNT(*) FILTER (WHERE status <> 'done') AS open_tasks, "
                              "COUNT(*) FILTER (WHERE status <> 'done' AND due_date < CURRENT_DATE) AS overdue FROM ws_tasks WHERE assignee_id = :u AND group_id = ANY(:g)", u=user["user_id"], g=gids)
        by = await s.all(c, "SELECT status, COUNT(*) AS n FROM ws_tasks WHERE group_id = ANY(:g) GROUP BY status", g=gids)
        return {"groups": len(gids), "my_open_tasks": mine["open_tasks"], "my_overdue_tasks": mine["overdue"],
                "open_threads": await s.scalar(c, "SELECT COUNT(*) FROM ws_threads WHERE status = 'open' AND group_id = ANY(:g)", g=gids),
                "shared_items": await s.scalar(c, "SELECT COUNT(*) FROM ws_shares WHERE group_id = ANY(:g)", g=gids),
                "tasks_by_status": {r["status"]: r["n"] for r in by},
                "unread": await s.scalar(c, "SELECT COUNT(*) FROM ws_notifications WHERE user_id = :u AND NOT is_read", u=user["user_id"])}


@router.get("/users")
async def find_users(q: str = Query("", max_length=50), limit: int = Query(20, ge=1, le=500), group_id: Optional[int] = Query(None, ge=1), user=Depends(get_current_user)):
    """Username search for starting a chat and adding members: any signed-in user, active accounts only, never yourself, only the
    username (no role, no e-mail).  With group_id, people already in that group are flagged so the picker can grey them out."""
    s = S()
    async with s.engine.connect() as c:
        rows = await s.all(c, "SELECT id AS user_id, username FROM users WHERE COALESCE(is_active, TRUE) AND id <> :me AND username ILIKE :q ESCAPE '\\' "
                              "ORDER BY (lower(username) = lower(:raw)) DESC, (username ILIKE :pre ESCAPE '\\') DESC, username LIMIT :l",
                           me=user["user_id"], q=_like(q), raw=q, pre=_like(q)[1:], l=limit)
        if group_id and rows:
            have = {r["user_id"] for r in await s.all(c, "SELECT user_id FROM ws_members WHERE group_id = :g AND user_id = ANY(:u)", g=group_id, u=[r["user_id"] for r in rows])}
            for r in rows:
                r["member"] = r["user_id"] in have
    return {"items": rows}


# ------------------------------------------------------------------------------------------------ groups
_GROUP_LIST = """
SELECT g.*, mm.role AS member_role, (SELECT COUNT(*) FROM ws_members x WHERE x.group_id = g.id) AS member_count,
       (SELECT COUNT(*) FROM ws_threads t WHERE t.group_id = g.id AND t.status = 'open') AS open_threads,
       (SELECT COUNT(*) FROM ws_tasks k WHERE k.group_id = g.id AND k.status <> 'done') AS open_tasks,
       (SELECT COUNT(*) FROM ws_shares h WHERE h.group_id = g.id) AS share_count
FROM ws_groups g LEFT JOIN ws_members mm ON mm.group_id = g.id AND mm.user_id = :u
"""


@router.get("/groups")
async def list_groups(limit: int = Page(100), offset: int = Query(0, ge=0, le=100000), user=Depends(get_current_user)):
    s = S()
    where = "" if is_platform_admin(user) else "WHERE mm.user_id IS NOT NULL"
    async with s.engine.connect() as c:
        rows = await s.all(c, f"{_GROUP_LIST} {where} ORDER BY lower(g.name) LIMIT :l OFFSET :o", u=user["user_id"], l=limit, o=offset)
        total = await s.scalar(c, f"SELECT COUNT(*) FROM ws_groups g LEFT JOIN ws_members mm ON mm.group_id = g.id AND mm.user_id = :u {where}", u=user["user_id"])
    for r in rows:
        r["my_role"] = "Admin" if is_platform_admin(user) else r["member_role"]
    return _page(rows, total, limit, offset)


async def _group_detail(s: Store, c, user, gid: int) -> dict:
    ctx = await s.group_ctx(c, user, gid)
    members = await s.all(c, "SELECT user_id, username, role, added_at FROM ws_members WHERE group_id = :g ORDER BY lower(username)", g=gid)
    return {**ctx["group"], "my_role": ctx["role"], "is_member": ctx["member_role"] is not None, "members": members}


@router.post("/groups", status_code=201)
async def create_group(body: GroupIn, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        if await s.scalar(c, "SELECT COUNT(*) FROM ws_groups") >= MAX_GROUPS:
            raise WsError(409, "Group limit reached")
        if not is_platform_admin(user) and await s.scalar(c, "SELECT COUNT(*) FROM ws_groups WHERE created_by = :u AND kind = 'normal'", u=user["user_id"]) >= MAX_GROUPS_PER_USER:
            raise WsError(409, f"You can create at most {MAX_GROUPS_PER_USER} groups")
        if await s.scalar(c, "SELECT EXISTS (SELECT 1 FROM ws_groups WHERE lower(name) = lower(:n))", n=body.name):
            raise WsError(409, "A group with this name already exists")
        g = await s.one(c, "INSERT INTO ws_groups (name, description, created_by, created_by_name) VALUES (:n, :d, :u, :un) RETURNING id", n=body.name, d=body.description, u=user["user_id"], un=user["username"])
        gid = g["id"]
        wanted = {user["username"].lower(): ("Admin", user)}
        for m in body.members:
            u = await s.lookup_user(c, m.username)
            if not u:
                raise WsError(400, f"Unknown user: {m.username}")
            if u["user_id"] != user["user_id"]:
                wanted[u["username"].lower()] = (m.role, u)
        for role, u in wanted.values():
            await s.ex(c, "INSERT INTO ws_members (group_id, user_id, username, role, added_by) VALUES (:g, :u, :n, :r, :a)", g=gid, u=u["user_id"], n=u["username"], r=role, a=user["user_id"])
        await s.audit(c, user, "group.create", gid, "group", gid, {"name": body.name, "members": {u["username"]: r for r, u in wanted.values()}})
        await s.activity(c, user, gid, "created", "group", gid, f"{user['username']} created the group")
        return await _group_detail(s, c, user, gid)


@router.get("/groups/{gid}")
async def get_group(gid: int, user=Depends(get_current_user)):
    s = S()
    async with s.engine.connect() as c:
        return await _group_detail(s, c, user, gid)


@router.patch("/groups/{gid}")
async def patch_group(gid: int, body: GroupPatch, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        ctx = await s.group_ctx(c, user, gid, "admin")
        ch = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
        if "name" in ch and ctx["group"].get("kind", "normal") != "normal":
            raise WsError(409, "Default groups cannot be renamed")
        if "name" in ch and await s.scalar(c, "SELECT EXISTS (SELECT 1 FROM ws_groups WHERE lower(name) = lower(:n) AND id <> :g)", n=ch["name"], g=gid):
            raise WsError(409, "A group with this name already exists")
        if ch:
            await s.ex(c, "UPDATE ws_groups SET name = COALESCE(:n, name), description = COALESCE(:d, description), updated_at = NOW() WHERE id = :g", n=ch.get("name"), d=ch.get("description"), g=gid)
            await s.audit(c, user, "group.update", gid, "group", gid, ch)
            await s.activity(c, user, gid, "updated", "group", gid, f"{user['username']} updated the group")
        return await _group_detail(s, c, user, gid)


@router.delete("/groups/{gid}")
async def delete_group(gid: int, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        ctx = await s.group_ctx(c, user, gid, "admin")
        if ctx["group"].get("kind", "normal") != "normal":
            raise WsError(409, "Default groups cannot be deleted")
        await s.audit(c, user, "group.delete", gid, "group", gid, {"name": ctx["group"]["name"]})
        await s.ex(c, "DELETE FROM ws_chat_files WHERE channel = :ch", ch=f"g:{gid}")      # files sent in this group's chat (no FK: they are keyed by channel)
        await s.ex(c, "DELETE FROM ws_groups WHERE id = :g", g=gid)
        await s.ex(c, "DELETE FROM ws_notifications WHERE group_id = :g", g=gid)
    return {"deleted": gid}


@router.post("/groups/{gid}/members", status_code=201)
async def add_member(gid: int, body: MemberIn, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        await s.group_ctx(c, user, gid, "admin")
        u = await s.lookup_user(c, body.username)
        if not u:
            raise WsError(404, f"Unknown user: {body.username}")
        if await s.scalar(c, "SELECT COUNT(*) FROM ws_members WHERE group_id = :g", g=gid) >= MAX_MEMBERS:
            raise WsError(409, "Member limit reached")
        if await s.scalar(c, "SELECT EXISTS (SELECT 1 FROM ws_members WHERE group_id = :g AND user_id = :u)", g=gid, u=u["user_id"]):
            raise WsError(409, "Already a member")
        await s.ex(c, "INSERT INTO ws_members (group_id, user_id, username, role, added_by) VALUES (:g, :u, :n, :r, :a)", g=gid, u=u["user_id"], n=u["username"], r=body.role, a=user["user_id"])
        await s.audit(c, user, "member.add", gid, "user", u["user_id"], {"username": u["username"], "role": body.role})
        await s.activity(c, user, gid, "member_added", "user", u["user_id"], f"{user['username']} added {u['username']} as {body.role}")
        return await _group_detail(s, c, user, gid)


@router.patch("/groups/{gid}/members/{uid}")
async def set_member_role(gid: int, uid: int, body: RolePatch, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        ctx = await s.group_ctx(c, user, gid, "admin")
        m = await _member(s, c, gid, uid)
        if m["role"] == "Admin" and body.role != "Admin" and not ctx["platform"] and await _other_admins(s, c, gid, uid) == 0:
            raise WsError(409, "A group needs at least one Admin")
        await s.ex(c, "UPDATE ws_members SET role = :r WHERE group_id = :g AND user_id = :u", r=body.role, g=gid, u=uid)
        await s.audit(c, user, "member.role", gid, "user", uid, {"username": m["username"], "from": m["role"], "to": body.role})
        await s.activity(c, user, gid, "member_role", "user", uid, f"{user['username']} made {m['username']} {body.role}")
        return await _group_detail(s, c, user, gid)


@router.delete("/groups/{gid}/members/{uid}")
async def remove_member(gid: int, uid: int, user=Depends(get_current_user)):
    """Admins remove anyone; any member may leave."""
    s = S()
    async with s.tx() as c:
        ctx = await s.group_ctx(c, user, gid, "read" if uid == user["user_id"] else "admin")
        m = await _member(s, c, gid, uid)
        if ctx["group"].get("kind", "normal") == "admins":
            raise WsError(409, "Membership of the Administrators group follows the user's role (change the role in User Management)")
        handed = None
        if m["role"] == "Admin" and await _other_admins(s, c, gid, uid) == 0:
            # The last Admin leaves (or is removed): hand the group to the longest-standing member, like Telegram's owner leaving.
            nxt = await s.one(c, "SELECT user_id, username FROM ws_members WHERE group_id = :g AND user_id <> :u ORDER BY (role = 'Maintainer') DESC, added_at, user_id LIMIT 1", g=gid, u=uid)
            if nxt:
                await s.ex(c, "UPDATE ws_members SET role = 'Admin' WHERE group_id = :g AND user_id = :n", g=gid, n=nxt["user_id"])
                handed = nxt["username"]
        await s.ex(c, "DELETE FROM ws_members WHERE group_id = :g AND user_id = :u", g=gid, u=uid)
        if await s.scalar(c, "SELECT COUNT(*) FROM ws_members WHERE group_id = :g", g=gid) == 0 and ctx["group"].get("kind", "normal") == "normal":
            # nobody is left: the group goes with them (its files, notifications and audit trail follow, as with an explicit delete)
            await s.audit(c, user, "group.delete", gid, "group", gid, {"name": ctx["group"]["name"], "reason": "last member left"})
            await s.ex(c, "DELETE FROM ws_chat_files WHERE channel = :ch", ch=f"g:{gid}")
            await s.ex(c, "DELETE FROM ws_groups WHERE id = :g", g=gid)
            await s.ex(c, "DELETE FROM ws_notifications WHERE group_id = :g", g=gid)
            return {"removed": uid, "group_deleted": True}
        freed = await s.ex(c, "UPDATE ws_tasks SET assignee_id = NULL, assignee_name = NULL, updated_at = NOW() WHERE group_id = :g AND assignee_id = :u AND status <> 'done'", g=gid, u=uid)
        await s.audit(c, user, "member.remove", gid, "user", uid, {"username": m["username"], "unassigned_tasks": freed, "new_admin": handed})
        await s.activity(c, user, gid, "member_removed", "user", uid, f"{m['username']} {'left' if uid == user['user_id'] else 'was removed from'} the group" + (f"; {handed} is now Admin" if handed else ""))
    return {"removed": uid, "new_admin": handed}


# ------------------------------------------------------------------------------------------------ shares
@router.get("/shares")
async def list_shares(group_id: Optional[int] = None, item_type: Optional[ItemType] = None, limit: int = Page(), offset: int = Query(0, ge=0, le=100000), user=Depends(get_current_user)):
    s = S()
    async with s.engine.connect() as c:
        gids = await _scope(s, c, user, group_id)
        p = dict(g=gids, t=item_type, l=limit, o=offset)
        w = "h.group_id = ANY(:g) AND (CAST(:t AS TEXT) IS NULL OR h.item_type = :t)"
        rows = await s.all(c, f"SELECT h.*, g.name AS group_name FROM ws_shares h JOIN ws_groups g ON g.id = h.group_id WHERE {w} ORDER BY h.id DESC LIMIT :l OFFSET :o", **p)
        total = await s.scalar(c, f"SELECT COUNT(*) FROM ws_shares h WHERE {w}", g=gids, t=item_type)
    return _page(rows, total, limit, offset)


@router.post("/groups/{gid}/shares", status_code=201)
async def create_share(gid: int, body: ShareIn, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        ctx = await s.group_ctx(c, user, gid, "share")
        await _verify_owner(s, c, user, body.item_type, body.item_ref)
        if await s.scalar(c, "SELECT EXISTS (SELECT 1 FROM ws_shares WHERE group_id = :g AND item_type = :t AND item_ref = :r)", g=gid, t=body.item_type, r=body.item_ref):
            raise WsError(409, "This item is already shared with the group")
        row = await s.one(c, "INSERT INTO ws_shares (group_id, item_type, item_ref, title, permission, shared_by, shared_by_name) VALUES (:g, :t, :r, :ti, :p, :u, :un) RETURNING *",
                          g=gid, t=body.item_type, r=body.item_ref, ti=body.title, p=body.permission, u=user["user_id"], un=user["username"])
        members = [r["user_id"] for r in await s.all(c, "SELECT user_id FROM ws_members WHERE group_id = :g", g=gid)]
        await s.notify(c, user, members, "share", gid, "share", row["id"], f"{user['username']} shared {body.item_type.replace('_', ' ')} \"{body.title}\" with {ctx['group']['name']}")
        await s.audit(c, user, "share.create", gid, "share", row["id"], {"item_type": body.item_type, "item_ref": body.item_ref, "permission": body.permission})
        await s.activity(c, user, gid, "shared", "share", row["id"], f"{user['username']} shared {body.item_type.replace('_', ' ')} \"{body.title}\" ({body.permission})")
    return row


async def _share_for_change(s: Store, c, user, sid: int):
    sh = await s.one(c, "SELECT * FROM ws_shares WHERE id = :i", i=sid)
    if not sh:
        raise WsError(404, "Share not found")
    ctx = await s.group_ctx(c, user, sh["group_id"])
    if ctx["rank"] < RANK["Maintainer"] and not (sh["shared_by"] == user["user_id"] and ctx["rank"] >= RANK["Tester"]):
        raise WsError(403, "Only the person who shared it, or a Maintainer/Admin, can change this share")
    return sh


@router.patch("/shares/{sid}")
async def patch_share(sid: int, body: SharePatch, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        sh = await _share_for_change(s, c, user, sid)
        ch = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
        row = await s.one(c, "UPDATE ws_shares SET permission = COALESCE(:p, permission), title = COALESCE(:t, title), updated_at = NOW() WHERE id = :i RETURNING *", p=ch.get("permission"), t=ch.get("title"), i=sid)
        await s.audit(c, user, "share.update", sh["group_id"], "share", sid, {"from": {"permission": sh["permission"], "title": sh["title"]}, "to": ch})
        await s.activity(c, user, sh["group_id"], "share_updated", "share", sid, f"{user['username']} changed sharing of \"{row['title']}\" to {row['permission']}")
    return row


@router.delete("/shares/{sid}")
async def delete_share(sid: int, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        sh = await _share_for_change(s, c, user, sid)
        await s.ex(c, "DELETE FROM ws_shares WHERE id = :i", i=sid)
        await s.audit(c, user, "share.delete", sh["group_id"], "share", sid, {"item_type": sh["item_type"], "item_ref": sh["item_ref"]})
        await s.activity(c, user, sh["group_id"], "unshared", "share", sid, f"{user['username']} stopped sharing \"{sh['title']}\"")
    return {"deleted": sid}


# ------------------------------------------------------------------------------------------------ threads
_THREAD_SQL = """SELECT t.*, g.name AS group_name, (SELECT COUNT(*) FROM ws_comments c WHERE c.thread_id = t.id) AS comment_count
                 FROM ws_threads t JOIN ws_groups g ON g.id = t.group_id"""


@router.get("/threads")
async def list_threads(group_id: Optional[int] = None, status: Optional[Literal["open", "resolved"]] = None, target_type: Optional[TargetType] = None,
                       target_ref: Optional[str] = Query(None, max_length=120), q: str = Query("", max_length=100),
                       limit: int = Page(), offset: int = Query(0, ge=0, le=100000), user=Depends(get_current_user)):
    s = S()
    async with s.engine.connect() as c:
        gids = await _scope(s, c, user, group_id)
        w = ("t.group_id = ANY(:g) AND (CAST(:st AS TEXT) IS NULL OR t.status = :st) AND (CAST(:tt AS TEXT) IS NULL OR t.target_type = :tt) "
             "AND (CAST(:tr AS TEXT) IS NULL OR t.target_ref = :tr) AND (:q = '' OR t.title ILIKE :ql ESCAPE '\\')")
        p = dict(g=gids, st=status, tt=target_type, tr=target_ref, q=q, ql=_like(q))
        rows = await s.all(c, f"{_THREAD_SQL} WHERE {w} ORDER BY t.updated_at DESC, t.id DESC LIMIT :l OFFSET :o", l=limit, o=offset, **p)
        total = await s.scalar(c, f"SELECT COUNT(*) FROM ws_threads t WHERE {w}", **p)
    return _page(rows, total, limit, offset)


@router.post("/groups/{gid}/threads", status_code=201)
async def create_thread(gid: int, body: ThreadIn, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        ctx = await s.group_ctx(c, user, gid, "comment")
        t = await s.one(c, "INSERT INTO ws_threads (group_id, title, target_type, target_ref, t_from_s, t_to_s, created_by, created_by_name) VALUES (:g, :ti, :tt, :tr, :a, :b, :u, :un) RETURNING *",
                        g=gid, ti=body.title, tt=body.target_type, tr=body.target_ref, a=body.t_from_s, b=body.t_to_s, u=user["user_id"], un=user["username"])
        await s.audit(c, user, "thread.create", gid, "thread", t["id"], {"title": body.title, "target_type": body.target_type, "target_ref": body.target_ref})
        await s.activity(c, user, gid, "thread_opened", "thread", t["id"], f"{user['username']} opened discussion \"{body.title}\"")
        if body.body:
            await _comment(s, c, user, ctx, thread=t, body=body.body, parent_id=None)
    return t


async def _thread(s: Store, c, user, tid: int, need: str = "read"):
    t = await s.one(c, "SELECT * FROM ws_threads WHERE id = :i", i=tid)
    if not t:
        raise WsError(404, "Thread not found")
    return t, await s.group_ctx(c, user, t["group_id"], need)


@router.get("/threads/{tid}")
async def get_thread(tid: int, limit: int = Page(200), offset: int = Query(0, ge=0, le=100000), user=Depends(get_current_user)):
    s = S()
    async with s.engine.connect() as c:
        t, ctx = await _thread(s, c, user, tid)
        comments = await s.all(c, "SELECT * FROM ws_comments WHERE thread_id = :t ORDER BY id LIMIT :l OFFSET :o", t=tid, l=limit, o=offset)
        total = await s.scalar(c, "SELECT COUNT(*) FROM ws_comments WHERE thread_id = :t", t=tid)
    return {**t, "my_role": ctx["role"], "comments": _page(comments, total, limit, offset)}


@router.post("/threads/{tid}/comments", status_code=201)
async def comment_thread(tid: int, body: CommentIn, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        t, ctx = await _thread(s, c, user, tid, "comment")
        return await _comment(s, c, user, ctx, thread=t, body=body.body, parent_id=body.parent_id)


async def _set_thread_status(tid: int, status: str, user):
    s = S()
    async with s.tx() as c:
        t, ctx = await _thread(s, c, user, tid, "comment")
        if t["created_by"] != user["user_id"] and ctx["rank"] < RANK["Maintainer"]:
            raise WsError(403, "Only the thread's author or a Maintainer/Admin can resolve or reopen it")
        if t["status"] == status:
            raise WsError(409, f"Thread is already {status}")
        await s.ex(c, "UPDATE ws_threads SET status = :s, updated_at = NOW(), resolved_by_name = :rb, resolved_at = CASE WHEN :res THEN NOW() ELSE NULL END WHERE id = :i",
                   s=status, res=status == "resolved", rb=user["username"] if status == "resolved" else None, i=tid)
        verb = "resolved" if status == "resolved" else "reopened"
        await s.notify(c, user, {t["created_by"]}, "comment", t["group_id"], "thread", tid, f"{user['username']} {verb} your thread \"{t['title']}\"")
        await s.audit(c, user, f"thread.{status}" if status == "resolved" else "thread.reopen", t["group_id"], "thread", tid, {"title": t["title"]})
        await s.activity(c, user, t["group_id"], verb, "thread", tid, f"{user['username']} {verb} \"{t['title']}\"")
        return await s.one(c, "SELECT * FROM ws_threads WHERE id = :i", i=tid)


@router.post("/threads/{tid}/resolve")
async def resolve_thread(tid: int, user=Depends(get_current_user)):
    return await _set_thread_status(tid, "resolved", user)


@router.post("/threads/{tid}/reopen")
async def reopen_thread(tid: int, user=Depends(get_current_user)):
    return await _set_thread_status(tid, "open", user)


@router.delete("/threads/{tid}")
async def delete_thread(tid: int, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        t, ctx = await _thread(s, c, user, tid, "comment")
        if t["created_by"] != user["user_id"] and ctx["rank"] < RANK["Maintainer"]:
            raise WsError(403, "Only the thread's author or a Maintainer/Admin can delete it")
        await s.ex(c, "DELETE FROM ws_threads WHERE id = :i", i=tid)
        await s.audit(c, user, "thread.delete", t["group_id"], "thread", tid, {"title": t["title"]})
        await s.activity(c, user, t["group_id"], "thread_deleted", None, None, f"{user['username']} deleted discussion \"{t['title']}\"")
    return {"deleted": tid}


@router.delete("/comments/{cid}")
async def delete_comment(cid: int, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        cm = await s.one(c, "SELECT * FROM ws_comments WHERE id = :i", i=cid)
        if not cm:
            raise WsError(404, "Comment not found")
        ctx = await s.group_ctx(c, user, cm["group_id"], "comment")
        if cm["author_id"] != user["user_id"] and ctx["rank"] < RANK["Maintainer"]:
            raise WsError(403, "Only the author or a Maintainer/Admin can delete a comment")
        await s.ex(c, "DELETE FROM ws_comments WHERE id = :i", i=cid)
        await s.audit(c, user, "comment.delete", cm["group_id"], "comment", cid, {"thread_id": cm["thread_id"], "task_id": cm["task_id"], "author": cm["author_name"]})
    return {"deleted": cid}


# ------------------------------------------------------------------------------------------------ tasks
_TASK_SQL = """SELECT k.*, g.name AS group_name, (SELECT COUNT(*) FROM ws_comments c WHERE c.task_id = k.id) AS comment_count
               FROM ws_tasks k JOIN ws_groups g ON g.id = k.group_id"""
_PRIO_ORDER = "CASE k.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'med' THEN 2 ELSE 3 END"


@router.get("/tasks")
async def list_tasks(group_id: Optional[int] = None, status: Optional[TStatus] = None, priority: Optional[Priority] = None, assignee_id: Optional[int] = None,
                     unassigned: bool = False, q: str = Query("", max_length=100), limit: int = Page(), offset: int = Query(0, ge=0, le=100000), user=Depends(get_current_user)):
    s = S()
    async with s.engine.connect() as c:
        gids = await _scope(s, c, user, group_id)
        w = ("k.group_id = ANY(:g) AND (CAST(:st AS TEXT) IS NULL OR k.status = :st) AND (CAST(:pr AS TEXT) IS NULL OR k.priority = :pr) "
             "AND (CAST(:asg AS INTEGER) IS NULL OR k.assignee_id = :asg) AND (NOT :un OR k.assignee_id IS NULL) AND (:q = '' OR k.title ILIKE :ql ESCAPE '\\')")
        p = {"g": gids, "st": status, "pr": priority, "asg": assignee_id, "un": unassigned, "q": q, "ql": _like(q)}
        rows = await s.all(c, f"{_TASK_SQL} WHERE {w} ORDER BY {_PRIO_ORDER}, k.due_date NULLS LAST, k.id DESC LIMIT :l OFFSET :o", l=limit, o=offset, **p)
        total = await s.scalar(c, f"SELECT COUNT(*) FROM ws_tasks k WHERE {w}", **p)
    return _page(rows, total, limit, offset)


async def _check_assets(s: Store, c, gid: int, ev) -> None:
    """An asset link must point at an item of the task's own group library (no leaking another group's files)."""
    ids = [e.ref for e in (ev or []) if getattr(e, "type", None) == "asset"]
    if not ids:
        return
    if not all(i.isdigit() for i in ids):
        raise WsError(422, "An asset link is the number of a library item")
    found = await s.scalar(c, "SELECT COUNT(*) FROM ws_items WHERE group_id = :g AND id = ANY(:i)", g=gid, i=[int(i) for i in set(ids)])
    if found != len(set(ids)):
        raise WsError(422, "Attach only items shared in this group's library")


def _ev(ev) -> str:
    return js([e.model_dump(exclude_none=True) for e in ev])


@router.post("/groups/{gid}/tasks", status_code=201)
async def create_task(gid: int, body: TaskIn, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        await s.group_ctx(c, user, gid, "admin")          # only group Admins / platform admins hand out tasks
        if await s.scalar(c, "SELECT COUNT(*) FROM ws_tasks WHERE group_id = :g", g=gid) >= MAX_TASKS_PER_GROUP:
            raise WsError(409, "Task limit reached for this group")
        asg = await _assignee(s, c, user, gid, body.assignee_id) if body.assignee_id is not None else None
        await _check_assets(s, c, gid, body.evidence)
        t = await s.one(c, "INSERT INTO ws_tasks (group_id, title, description, assignee_id, assignee_name, priority, status, due_date, evidence, created_by, created_by_name) "
                           "VALUES (:g, :ti, :d, :a, :an, :p, :s, :due, CAST(:ev AS JSONB), :u, :un) RETURNING *",
                        g=gid, ti=body.title, d=body.description, a=asg and asg["user_id"], an=asg and asg["username"], p=body.priority, s=body.status, due=body.due_date,
                        ev=_ev(body.evidence), u=user["user_id"], un=user["username"])
        if asg:
            await s.notify(c, user, {asg["user_id"]}, "assignment", gid, "task", t["id"], f"{user['username']} assigned you task \"{body.title}\"")
        await s.audit(c, user, "task.create", gid, "task", t["id"], {"title": body.title, "assignee": asg and asg["username"], "priority": body.priority})
        await s.activity(c, user, gid, "task_created", "task", t["id"], f"{user['username']} created task \"{body.title}\"" + (f" for {asg['username']}" if asg else ""))
    return t


async def _task(s: Store, c, user, kid: int, need: str = "read"):
    t = await s.one(c, "SELECT * FROM ws_tasks WHERE id = :i", i=kid)
    if not t:
        raise WsError(404, "Task not found")
    return t, await s.group_ctx(c, user, t["group_id"], need)


@router.get("/tasks/{kid}")
async def get_task(kid: int, limit: int = Page(200), offset: int = Query(0, ge=0, le=100000), user=Depends(get_current_user)):
    s = S()
    async with s.engine.connect() as c:
        t, ctx = await _task(s, c, user, kid)
        comments = await s.all(c, "SELECT * FROM ws_comments WHERE task_id = :t ORDER BY id LIMIT :l OFFSET :o", t=kid, l=limit, o=offset)
        total = await s.scalar(c, "SELECT COUNT(*) FROM ws_comments WHERE task_id = :t", t=kid)
    return {**t, "my_role": ctx["role"], "comments": _page(comments, total, limit, offset)}


@router.patch("/tasks/{kid}")
async def patch_task(kid: int, body: TaskPatch, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        t, ctx = await _task(s, c, user, kid, "read")
        is_admin = ctx["rank"] >= RANK["Admin"]
        if not is_admin:
            # the assignee may only move their own task between todo / doing / blocked; finishing goes through "submit result"
            if user["user_id"] != t["assignee_id"]:
                raise WsError(403, "Only a group Admin or the task's assignee can change it")
            if body.model_fields_set - {"status"} or body.status not in ("todo", "doing", "blocked"):
                raise WsError(403, "You can set your task to todo, doing or blocked; use \"Submit result\" to finish it, an Admin approves it")
            if t["status"] in ("review", "done"):
                raise WsError(409, "This task was already submitted; an Admin decides on it")
        ch = body.model_fields_set
        sets, p, diff = [], {"i": kid}, {}
        for f in ("title", "description", "priority", "status", "due_date"):
            if f in ch:
                v = getattr(body, f)
                if v is None and f != "due_date":
                    raise WsError(422, f"{f} cannot be null")
                if v != t[f]:
                    sets.append(f"{f} = :{f}"); p[f] = v; diff[f] = {"from": t[f], "to": v}
        asg = None
        if "assignee_id" in ch and body.assignee_id != t["assignee_id"]:
            asg = await _assignee(s, c, user, t["group_id"], body.assignee_id) if body.assignee_id is not None else None
            sets += ["assignee_id = :aid", "assignee_name = :an"]; p["aid"] = asg and asg["user_id"]; p["an"] = asg and asg["username"]
            diff["assignee"] = {"from": t["assignee_name"], "to": asg and asg["username"]}
        if "evidence" in ch:
            if body.evidence is None:
                raise WsError(422, "evidence cannot be null")
            await _check_assets(s, c, t["group_id"], body.evidence)
            sets.append("evidence = CAST(:ev AS JSONB)"); p["ev"] = _ev(body.evidence); diff["evidence"] = {"links": len(body.evidence)}
        if not sets:
            return {**t}
        row = await s.one(c, f"UPDATE ws_tasks SET {', '.join(sets)}, updated_at = NOW() WHERE id = :i RETURNING *", **p)
        if asg:
            await s.notify(c, user, {asg["user_id"]}, "assignment", t["group_id"], "task", kid, f"{user['username']} assigned you task \"{row['title']}\"")
        await s.audit(c, user, "task.update", t["group_id"], "task", kid, diff)
        verb = f"moved task \"{row['title']}\" to {row['status']}" if "status" in diff else f"updated task \"{row['title']}\""
        await s.activity(c, user, t["group_id"], "task_updated", "task", kid, f"{user['username']} {verb}")
    return row


@router.delete("/tasks/{kid}")
async def delete_task(kid: int, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        t, ctx = await _task(s, c, user, kid, "admin")
        await s.ex(c, "DELETE FROM ws_tasks WHERE id = :i", i=kid)
        await s.audit(c, user, "task.delete", t["group_id"], "task", kid, {"title": t["title"]})
        await s.activity(c, user, t["group_id"], "task_deleted", None, None, f"{user['username']} deleted task \"{t['title']}\"")
    return {"deleted": kid}


class SubmitIn(_In):
    note: str = Field(min_length=1, max_length=4000)
    evidence: List[EvidenceIn] = Field(default_factory=list, max_length=10)


class ReviewIn(_In):
    decision: Literal["approve", "changes"]
    note: str = Field("", max_length=4000)


@router.post("/tasks/{kid}/submit")
async def submit_task(kid: int, body: SubmitIn, user=Depends(get_current_user)):
    """The assignee returns the result: a note plus links to what they produced (run / comparison / scenario / time range).
    The task moves to 'review'; the Admin who assigned it is notified and approves it or asks for changes."""
    s = S()
    async with s.tx() as c:
        t, ctx = await _task(s, c, user, kid, "comment")
        if user["user_id"] != t["assignee_id"] and ctx["rank"] < RANK["Admin"]:
            raise WsError(403, "Only the assignee (or an Admin) can submit the result")
        if t["status"] == "done":
            raise WsError(409, "This task is already done")
        await _check_assets(s, c, t["group_id"], body.evidence)
        ev = list(t["evidence"] or []) + [e.model_dump(exclude_none=True) | {"by": user["username"]} for e in body.evidence]
        if len(ev) > 40:
            raise WsError(409, "Too many evidence links on this task")
        row = await s.one(c, "UPDATE ws_tasks SET status = 'review', result_note = :n, submitted_at = NOW(), submitted_by = :u, evidence = CAST(:ev AS JSONB), updated_at = NOW() WHERE id = :i RETURNING *",
                          n=body.note, ev=js(ev), i=kid, u=user["user_id"])
        await s.ex(c, "INSERT INTO ws_comments (group_id, task_id, author_id, author_name, body) VALUES (:g, :t, :u, :un, :b)",
                   g=t["group_id"], t=kid, u=user["user_id"], un=user["username"], b="Result submitted: " + body.note)
        await s.notify(c, user, {t["created_by"]}, "task", t["group_id"], "task", kid, f"{user['username']} submitted a result for task \"{t['title']}\" - waiting for your review")
        await s.audit(c, user, "task.submit", t["group_id"], "task", kid, {"evidence": len(body.evidence)})
        await s.activity(c, user, t["group_id"], "task_result", "task", kid, f"{user['username']} submitted a result for task \"{t['title']}\"")
    return row


@router.post("/tasks/{kid}/review")
async def review_task(kid: int, body: ReviewIn, user=Depends(get_current_user)):
    """Admin decision on a submitted task: approve -> done, changes -> back to doing with the note."""
    s = S()
    async with s.tx() as c:
        t, ctx = await _task(s, c, user, kid, "admin")
        if t["status"] != "review":
            raise WsError(409, "Only a submitted task can be reviewed")
        if t.get("submitted_by") == user["user_id"] and await _other_admins(s, c, t["group_id"], user["user_id"]):
            raise WsError(403, "You submitted this result yourself: another Admin of the group must review it")
        new = "done" if body.decision == "approve" else "doing"
        row = await s.one(c, "UPDATE ws_tasks SET status = :s, reviewed_by_name = :r, review_note = :n, updated_at = NOW() WHERE id = :i RETURNING *",
                          s=new, r=user["username"], n=body.note, i=kid)
        text_ = ("Approved" if new == "done" else "Changes requested") + (": " + body.note if body.note else "")
        await s.ex(c, "INSERT INTO ws_comments (group_id, task_id, author_id, author_name, body) VALUES (:g, :t, :u, :un, :b)",
                   g=t["group_id"], t=kid, u=user["user_id"], un=user["username"], b=text_)
        await s.notify(c, user, {t["assignee_id"]} if t["assignee_id"] else set(), "task", t["group_id"], "task", kid,
                       f"{user['username']} {'approved' if new == 'done' else 'asked for changes on'} your result for \"{t['title']}\"")
        await s.audit(c, user, "task.review", t["group_id"], "task", kid, {"decision": body.decision})
        await s.activity(c, user, t["group_id"], "task_updated", "task", kid, f"{user['username']} {'approved' if new == 'done' else 'asked for changes on'} task \"{t['title']}\"")
    return row


@router.post("/tasks/{kid}/comments", status_code=201)
async def comment_task(kid: int, body: CommentIn, user=Depends(get_current_user)):
    s = S()
    async with s.tx() as c:
        t, ctx = await _task(s, c, user, kid, "comment")
        return await _comment(s, c, user, ctx, task=t, body=body.body, parent_id=body.parent_id)


# ------------------------------------------------------------------------------------------------ notifications / activity / audit
@router.get("/notifications")
async def list_notifications(unread_only: bool = False, limit: int = Page(), offset: int = Query(0, ge=0, le=100000), user=Depends(get_current_user)):
    s = S()
    async with s.engine.connect() as c:
        w = "user_id = :u" + (" AND NOT is_read" if unread_only else "")
        rows = await s.all(c, f"SELECT * FROM ws_notifications WHERE {w} ORDER BY id DESC LIMIT :l OFFSET :o", u=user["user_id"], l=limit, o=offset)
        total = await s.scalar(c, f"SELECT COUNT(*) FROM ws_notifications WHERE {w}", u=user["user_id"])
        unread = await s.scalar(c, "SELECT COUNT(*) FROM ws_notifications WHERE user_id = :u AND NOT is_read", u=user["user_id"])
    return {**_page(rows, total, limit, offset), "unread": unread}


@router.get("/notifications/unread-count")
async def unread_count(user=Depends(get_current_user)):
    s = S()
    async with s.engine.connect() as c:
        return {"unread": await s.scalar(c, "SELECT COUNT(*) FROM ws_notifications WHERE user_id = :u AND NOT is_read", u=user["user_id"])}


@router.post("/notifications/read")
async def mark_read(body: ReadIn, user=Depends(get_current_user)):
    """Only ever touches the caller's own notifications.  Reading is not a mutation of shared content, so no audit row."""
    if not body.all and not body.ids:
        raise WsError(400, "Give ids or all=true")
    s = S()
    async with s.tx() as c:
        n = await s.ex(c, "UPDATE ws_notifications SET is_read = TRUE WHERE user_id = :u AND NOT is_read AND (:a OR id = ANY(:ids))", u=user["user_id"], a=body.all, ids=body.ids)
        unread = await s.scalar(c, "SELECT COUNT(*) FROM ws_notifications WHERE user_id = :u AND NOT is_read", u=user["user_id"])
    return {"marked": n, "unread": unread}


@router.get("/activity")
async def activity(group_id: Optional[int] = None, limit: int = Page(), offset: int = Query(0, ge=0, le=100000), user=Depends(get_current_user)):
    s = S()
    async with s.engine.connect() as c:
        gids = await _scope(s, c, user, group_id)
        rows = await s.all(c, "SELECT a.*, g.name AS group_name FROM ws_activity a JOIN ws_groups g ON g.id = a.group_id WHERE a.group_id = ANY(:g) ORDER BY a.id DESC LIMIT :l OFFSET :o", g=gids, l=limit, o=offset)
        total = await s.scalar(c, "SELECT COUNT(*) FROM ws_activity WHERE group_id = ANY(:g)", g=gids)
    return _page(rows, total, limit, offset)


@router.get("/groups/{gid}/audit")
async def group_audit(gid: int, action: str = Query("", max_length=40), limit: int = Page(), offset: int = Query(0, ge=0, le=100000), user=Depends(get_current_user)):
    s = S()
    async with s.engine.connect() as c:
        await s.group_ctx(c, user, gid, "admin")
        w = "group_id = :g AND (:a = '' OR action LIKE :al ESCAPE '\\')"
        p = dict(g=gid, a=action, al=_like(action)[1:])   # prefix match
        rows = await s.all(c, f"SELECT * FROM ws_audit WHERE {w} ORDER BY id DESC LIMIT :l OFFSET :o", l=limit, o=offset, **p)
        total = await s.scalar(c, f"SELECT COUNT(*) FROM ws_audit WHERE {w}", **p)
    return _page(rows, total, limit, offset)


@router.get("/audit")
async def global_audit(limit: int = Page(), offset: int = Query(0, ge=0, le=100000), user=Depends(get_current_user)):
    if not is_platform_admin(user):
        raise WsError(403, "Platform admins only")
    s = S()
    async with s.engine.connect() as c:
        rows = await s.all(c, "SELECT * FROM ws_audit ORDER BY id DESC LIMIT :l OFFSET :o", l=limit, o=offset)
        total = await s.scalar(c, "SELECT COUNT(*) FROM ws_audit")
    return _page(rows, total, limit, offset)
