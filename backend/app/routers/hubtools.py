"""General-purpose hub traffic: send ANY message (SLE or RLC) with caller-chosen MMTP admin data, and watch what a receiver-only
(subscriber) session receives.  Independent of the order flow: nothing here touches order ids, counters or the order store, so the
existing 0001/0002/0003 path behaves exactly as before.
"""
import re

from fastapi import APIRouter, Depends, HTTPException

import admin_data as ad
import app_config as app_config_module
import audit_log
import feed_tap
from auth import get_current_user
from mmtp_manager import mmtp_manager
from routers import msggen

router = APIRouter()

MAX_PER_REQUEST = 5000
ADMIN_AREA = msggen.ADMIN_DATA_SIZE          # generated messages carry a 362-byte admin area in front of the body (spaces)


async def _layouts() -> dict:
    try:
        return ad.merge_layouts(await app_config_module.get_config("MMTP_ADMIN_LAYOUTS"))
    except Exception:
        return ad.merge_layouts(None)


def _body(text: str) -> str:
    """Strip the 362-byte blank admin area that generated / saved lines start with. The MMTP admin data actually sent is chosen
    separately (admin spec), so that area is only a placeholder."""
    t = text.rstrip("\r\n")
    if len(t) > ADMIN_AREA and t[:ADMIN_AREA].strip() == "":
        return t[ADMIN_AREA:]
    return t


@router.get("/api/admin-data/layouts")
async def layouts(current_user: dict = Depends(get_current_user)):
    lay = await _layouts()
    return {"types": ad.TYPES, "max_bytes": ad.ADMIN_MAX,
            "layouts": {k: {"title": v["title"], "size": v["size"], "verified": v["verified"], "documented": v.get("documented", False), "evidence": v.get("evidence", ""), "guide": v.get("guide", {}),
                        "family": v.get("family", "ascii"), "status": v.get("status", ""), "role": v.get("role", ""), "fields": v["fields"]} for k, v in lay.items()}}


@router.post("/api/admin-data/preview")
async def preview(spec: dict, current_user: dict = Depends(get_current_user)):
    lay = await _layouts()
    try:
        raw = ad.build(spec.get("admin"), 1, lay, on_member=str(spec.get("on_member") or ""))
    except ad.AdminDataError as e:
        raise HTTPException(status_code=400, detail=str(e))
    d = ad.describe(raw, lay)
    d["hex"] = raw.hex(" ")
    d["risks"] = ad.risks(spec.get("admin"), lay)  # why this type may get the session dropped ([] = everyday types)
    return d


@router.post("/api/hub/send-raw")
async def send_raw(spec: dict, current_user: dict = Depends(get_current_user)):
    """{hub_name, admin: {...default admin spec}, on_member, messages: [{text, admin?: {...}, on_member?}]}"""
    hub = spec.get("hub_name")
    msgs = spec.get("messages")
    if not hub or not isinstance(msgs, list) or not msgs:
        raise HTTPException(status_code=400, detail="hub_name and a non-empty messages list are required")
    if len(msgs) > MAX_PER_REQUEST:
        raise HTTPException(status_code=400, detail=f"at most {MAX_PER_REQUEST} messages per request")
    if not all(isinstance(m, dict) for m in msgs):
        raise HTTPException(status_code=400, detail="every entry of messages must be an object like {\"text\": \"...\"}")
    uid = current_user["user_id"]
    default_admin, default_member = spec.get("admin"), str(spec.get("on_member") or "")
    # an admin type that can get the live session dropped is only sent after the user confirmed it (see admin_data.risks)
    if not spec.get("confirm_risky"):
        lay = await _layouts()
        found: list = []
        for a in [default_admin, *[m.get("admin") for m in msgs if m.get("admin")]]:
            for r in ad.risks(a, lay):
                if r not in found:
                    found.append(r)
        if found:
            raise HTTPException(status_code=409, detail="confirm_required: " + " | ".join(found[:4]))
    items, meta = [], []
    for m in msgs:
        text = _body(str(m.get("text", "")))
        if not text.strip():
            items.append((None, "", "")); meta.append(("", "")); continue
        fam, typ = feed_tap.classify(text)
        # OnMember / MemberId: what the user typed, else the broker of the order itself (as the Orders tab does), else none
        member = str(m.get("on_member") or default_member or (ad.broker_from_app(text) if fam == "SLE" else ""))
        items.append((m.get("admin") or default_admin, text, member))
        meta.append((fam, typ))
    res = await mmtp_manager.send_raw(uid, hub, items)
    out = [{"ok": ok, "error": err, "family": f, "message_type": t, "length": len(it[1])} for (ok, err), (f, t), it in zip(res, meta, items)]
    sent = sum(1 for r in out if r["ok"])
    audit_log.write_audit_background(uid, current_user.get("username"), "raw_send",
                                     detail=f"{sent}/{len(out)} messages to hub '{hub}' (admin {(default_admin or {}).get('type', 'AUTO')})", severity="info")
    return {"sent": sent, "failed": len(out) - sent, "results": out}


def _tap(uid: int, hub: str):
    sess = mmtp_manager.sessions.get(f"{uid}_{hub}")
    if not sess or not sess.get("feed"):
        raise HTTPException(status_code=404, detail="No live receiver-only session for this hub")
    return sess["feed"]


@router.get("/api/feed/{hub}/recent")
async def feed_recent(hub: str, limit: int = 100, family: str = "", message_type: str = "", after: int = 0,
                      current_user: dict = Depends(get_current_user)):
    sess = mmtp_manager.sessions.get(f"{current_user['user_id']}_{hub}")
    if not sess or not sess.get("feed"):     # no receiver-only session: an empty answer, not an error (the panel stops polling)
        return {"tap": False, "total": 0, "counts": {}, "messages": []}
    tap = sess["feed"]
    rows = tap.recent(max(1, min(limit, 200)), family, message_type, after)
    # parse on demand, newest first, with the same parser the Orders tab uses
    parsed = (await msggen.parse({"text": "\n".join(r["text"] for r in rows)}, current_user))["messages"] if rows else []
    for r, p in zip(rows, parsed):
        r["fields"] = p.get("fields", [])
        r["title"] = p.get("title", "")
        if p.get("family"):
            r["family"], r["message_type"] = p["family"], p["message_type"]
    return {"tap": True, "total": tap.total, "counts": dict(tap.counts), "messages": rows}


@router.post("/api/feed/{hub}/clear")
async def feed_clear(hub: str, current_user: dict = Depends(get_current_user)):
    _tap(current_user["user_id"], hub).clear()
    return {"cleared": True}


@router.post("/api/admin-data/parse")
async def parse_admin(spec: dict, current_user: dict = Depends(get_current_user)):
    """Break an admin block into its named fields. {hex: "4233 ..."} for binary types or {text: "M0000001   ..."} for ASCII ones."""
    lay = await _layouts()
    try:
        if spec.get("hex"):
            raw = bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", str(spec["hex"])))
        else:
            raw = str(spec.get("text") or "").rstrip("\r\n").encode("ascii", errors="replace")
    except ValueError:
        raise HTTPException(status_code=400, detail="the hex text is not valid (use pairs of 0-9 / A-F)")
    if not raw or len(raw) > ad.ADMIN_MAX:
        raise HTTPException(status_code=400, detail=f"admin data must be 1..{ad.ADMIN_MAX} bytes")
    d = ad.describe(raw, lay)
    d["hex"] = raw.hex(" ")
    return d
