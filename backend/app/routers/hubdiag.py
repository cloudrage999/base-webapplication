"""Hub session diagnostics: explained refusals, event history, session info (profile, rate limit, stale config) and
admin-only protocol fault injection. Works the same for in-process sessions and sessions owned by hubd."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

import audit_log
import explain
from auth import get_current_user
from mmtp_manager import mmtp_manager
from mmtp_service import diag, hubd_client

router = APIRouter()


@router.get("/api/hub/explain")
async def explain_reasons(kind: Optional[str] = None, code: Optional[int] = None,
                          current_user: dict = Depends(get_current_user)):
    """The reason tables (for the UI), or one entry: ?kind=conx_nack&code=3."""
    if kind is None:
        return explain.all_reasons()
    if code is None:
        raise HTTPException(status_code=400, detail="code is required with kind")
    try:
        return explain.explain(kind, code)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/api/session/info")
async def session_info(hub_name: str, current_user: dict = Depends(get_current_user)):
    info = mmtp_manager.session_info(current_user["user_id"], hub_name)
    if info is None:
        raise HTTPException(status_code=404, detail="no live session for this hub")
    return info


@router.get("/api/session/events")
async def session_events(hub_name: str, manager: int = 0, sender: int = 0, receiver: int = 0,
                         current_user: dict = Depends(get_current_user)):
    """What the hub said and what the app did about it. Poll with the returned cursor (manager/sender/receiver)."""
    res = await mmtp_manager.session_events(current_user["user_id"], hub_name,
                                            {"manager": manager, "sender": sender, "receiver": receiver})
    if res is None:
        raise HTTPException(status_code=404, detail="no live session for this hub")
    return res


@router.get("/api/session/faults")
async def fault_catalog(hub_name: str, current_user: dict = Depends(get_current_user)):
    info = mmtp_manager.session_info(current_user["user_id"], hub_name)
    if info is None:
        raise HTTPException(status_code=404, detail="no live session for this hub")
    engine = "hubd" if hubd_client.enabled() else "python"
    return {"enabled": bool(info["faults_allowed"]) and current_user.get("role") == "admin", "engine": engine,
            "faults": diag.catalog(engine)}


@router.post("/api/session/fault")
async def arm_fault(data: dict, current_user: dict = Depends(get_current_user)):
    """Admin only, and only on a hub whose config opted in while the global FAULT_INJECTION_ENABLED switch is on."""
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Only an administrator may inject protocol faults")
    hub_name = data.get("hub_name")
    role = data.get("role") or "sender"
    fault = data.get("fault")
    if not hub_name or not fault or role not in ("sender", "receiver"):
        raise HTTPException(status_code=400, detail="hub_name, fault and role (sender|receiver) are required")
    try:
        param = int(data.get("param") or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="param must be a number")
    try:
        res = await mmtp_manager.arm_fault(current_user["user_id"], hub_name, role, fault, param)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e.args[0]))
    except PermissionError:
        raise HTTPException(status_code=403, detail="Fault injection is off: it needs the FAULT_INJECTION_ENABLED setting "
                                                    "(Configuration) AND 'allow fault injection' on this hub's config"
                                                    + (" (and HUBD_ALLOW_FAULTS=1 on the hubd container)" if hubd_client.enabled() else ""))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    audit_log.write_audit_background(current_user["user_id"], current_user.get("username"), "fault_injected",
                                     detail=f"{role} fault '{fault}' on hub '{hub_name}'", severity="warning")
    return res
