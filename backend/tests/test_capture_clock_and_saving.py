"""Demand 5: one clock for capture labels, and no stale result while Stop is still saving."""
import asyncio, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from scenarios import capture as C


def test_stamp_uses_the_browser_offset():
    # 2026-11-28 08:00:00 UTC is 11:30 in Tehran (UTC+03:30)
    assert C.capture_stamp(1795852800.0, 210) == "2026-11-28 11:30"


def test_stamp_without_offset_says_which_zone():
    assert "(UTC" in C.capture_stamp(1795852800.0, None)


def test_status_reports_saving_and_hides_the_previous_result():
    svc = C.CaptureService(svc=None)
    svc._last[7] = {"saved": False, "reason": "Nothing was sent", "capture_id": "7:1.0"}
    svc._saving[7] = "Capture 2026-11-28 11:30"
    assert svc.status(7) == {"active": False, "saving": True, "name": "Capture 2026-11-28 11:30"}
    assert svc.last(7) is None
    del svc._saving[7]
    assert svc.last(7)["capture_id"] == "7:1.0"
