"""Advanced tab admin data: the broker comes from the order when OnMember is blank, and session-dropping types need a confirmation."""
import asyncio, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import admin_data as ad


def _sle(code, broker, at):
    body = list(" " * 200)
    body[16:20] = code
    body[at:at + 3] = broker
    return "".join(body)


def test_broker_is_taken_from_the_order_like_the_orders_tab():
    assert ad.broker_from_app(_sle("0001", "123", 103)) == "123"
    assert ad.broker_from_app(_sle("0002", "456", 103)) == "456"
    assert ad.broker_from_app(_sle("0003", "789", 34)) == "789"
    assert ad.broker_from_app(_sle("0172", "999", 103)) == ""          # not an order: nothing invented
    assert ad.broker_from_app("short") == ""


def test_everyday_types_are_safe_and_others_need_confirmation():
    for t in ("AUTO", "M0", "E0", None):
        assert ad.risks({"type": t} if t else None) == []
    for t in ("A1", "A2", "E1", "G0", "B1", "B2", "B3", "B4", "B5", "RR"):
        assert ad.risks({"type": t}), t
    assert any("option #6" in r for r in ad.risks({"type": "B3"}))
    assert ad.risks({"type": "RAW", "raw": "E0{MSGID}{SENDTIME}"}) == []
    assert ad.risks({"type": "RAW", "raw": "A1xx"})
    assert any("exactly 72" in r for r in ad.risks({"type": "RAW", "raw": "E0" + " " * 10}))


def test_send_raw_asks_for_confirmation_before_a_risky_type(monkeypatch):
    import pytest
    from fastapi import HTTPException
    from routers import hubtools as H

    async def layouts():                     # no database here: the shared pool must not be bound to this test's event loop
        return ad.merge_layouts(None)
    monkeypatch.setattr(H, "_layouts", layouts)
    with pytest.raises(HTTPException) as e:
        asyncio.run(H.send_raw({"hub_name": "h", "admin": {"type": "B3"}, "messages": [{"text": "x" * 30}]}, {"user_id": 1, "username": "u"}))
    assert e.value.status_code == 409 and e.value.detail.startswith("confirm_required:")


def test_preview_lists_the_same_risks_so_the_ui_can_ask_first(monkeypatch):
    from routers import hubtools as H

    async def layouts():
        return ad.merge_layouts(None)
    monkeypatch.setattr(H, "_layouts", layouts)
    user = {"user_id": 1, "username": "u"}
    risky = asyncio.run(H.preview({"admin": {"type": "B3"}, "on_member": ""}, user))
    assert risky["risks"] == ad.risks({"type": "B3"}) and risky["risks"]
    assert asyncio.run(H.preview({"admin": {"type": "M0"}, "on_member": ""}, user))["risks"] == []
