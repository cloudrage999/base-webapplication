import os, sys, asyncio
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import admin_data as ad
import feed_tap
from mmtp_service.dynamic_sender import DynamicMMTPSender
from routers import hubtools as H, msggen as G


def run(c): return asyncio.run(c)


def test_auto_admin_is_byte_identical_to_the_classic_m0():
    s = DynamicMMTPSender("127.0.0.1", 1, "u", "p")
    classic, mid = s.create_m0_admin_data("ABC")
    from datetime import datetime
    mine = ad.build(None, int(mid), on_member="ABC", now=datetime.now())
    # the send time differs by at most the centisecond ticking: compare everything else
    assert len(mine) == len(classic) == 128
    assert mine[:26] == classic[:26] and mine[38:] == classic[38:]


def test_e0_fields_patches_and_raw():
    b = ad.build({"type": "E0", "fields": {"RouteData": "RC-RLC-5J"}, "patches": [{"offset": 67, "text": "ZZ"}]}, 5)
    assert b[:2] == b"E0" and b[2:26] == b"000005".ljust(24) and b[56:65] == b"RC-RLC-5J" and b[67:69] == b"ZZ" and len(b) == 72
    r = ad.build({"type": "RAW", "raw": "E0{MSGID}{SENDTIME}XY"}, 9)
    assert r[:2] == b"E0" and r[2:26].strip() == b"000009" and len(r) == 2 + 24 + 12 + 2 and r.endswith(b"XY")
    m = ad.build({"type": "RAW", "raw": "E0{MSGID}{SENDTIME}"}, 9, markers=True)
    assert m[2:26] == b"\x01" * 24 and m[26:38] == b"\x02" * 12
    for bad in ({"type": "RAW", "raw": ""}, {"type": "XX"}, {"type": "RAW", "raw": "x" * 300}):
        try:
            ad.build(bad, 1); assert False, bad
        except ad.AdminDataError:
            pass


def test_layout_override_is_validated_and_bad_json_is_ignored():
    lay = ad.merge_layouts('{"E0": {"size": 128, "fields": [{"name": "RouteData", "offset": 60, "length": 12}]}}')
    assert lay["E0"]["fields"][0]["offset"] == 60
    assert any(f["name"] == "RouteData" for f in ad.merge_layouts("{not json")["E0"]["fields"])
    assert ad.merge_layouts('{"E0": {"fields": [{"name": "X", "offset": 250, "length": 12}]}}')["E0"]["title"].startswith("E0")


def test_body_strips_only_a_blank_362_area():
    app = "x" * 16 + "0001" + "abc"
    assert H._body(" " * 362 + app) == app and H._body(app) == app and H._body("  " + app) == "  " + app


def test_classify_sle_and_rlc():
    sle = run(G.build({"family": "SLE", "message_type": "0001", "values": {}}, {}))["app_data"]
    rlc = run(G.build({"family": "RLC", "message_type": "5J", "values": {}}, {}))["app_data"]
    assert feed_tap.classify(sle) == ("SLE", "0001") and feed_tap.classify(rlc) == ("RLC", "5J")


def test_feed_tap_counts_ring_and_tick():
    t = feed_tap.FeedTap(1, "h")
    for i in range(3000):
        t.add(" " * 16 + "0172" + str(i))
    tk = t.tick()
    assert tk["total"] == 3000 and tk["counts"] == {"SLE:0172": 3000} and len(tk["rows"]) == feed_tap.TICK_ROWS
    assert len(t.ring) == feed_tap.RING and t.recent(5)[0]["seq"] == 3000
    t.clear(); assert t.total == 0 and not t.ring


def test_feed_counters_are_bounded():
    import feed_tap
    tap = feed_tap.FeedTap(1, "h")
    for i in range(20000):
        tap.add(" " * 16 + f"{i:04d}" + "x" * 10)
    assert len(tap.counts) <= feed_tap.MAX_TYPES + 1 and tap.total == 20000 and sum(tap.counts.values()) == 20000
    assert len(str(tap.tick())) < 40_000


def test_send_raw_rejects_non_object_messages():
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        asyncio.run(H.send_raw({"hub_name": "h", "messages": ["plain string"]}, {"user_id": 1, "username": "u"}))
    assert e.value.status_code == 400


def test_documented_catalog_has_exact_sizes_and_roundtrips():
    sizes = {"E1": 64, "E0": 72, "A1": 128, "A2": 128, "M0": 128, "G0": 255, "B1": 128, "B2": 128, "B3": 59, "B4": 95, "B5": 60, "RR": 22}
    for t, n in sizes.items():
        b = ad.build({"type": t}, 3)
        d = ad.describe(b)
        assert len(b) == n and d["type"] == t and d["size_ok"] and d["expected_size"] == n, t
        assert all(f["offset"] + f["length"] <= n for f in ad.DEFAULT_LAYOUTS[t]["fields"]), t
    assert ad.describe(b"E0" + b" " * 10)["size_ok"] is False          # known tag, wrong size: the hub would answer InvalidField/6


def test_m0_default_is_unchanged_and_binary_is_big_endian():
    m = ad.build(None, 7, on_member="123")
    assert m[:2] == b"M0" and m[2:26] == b"000007".ljust(24) and m[67:70] == b"123" and len(m) == 128
    b3 = ad.build({"type": "B3", "fields": {"OrdCapRcvTs": "258", "MemberId": "AB"}}, 1)
    assert b3[32:40] == (258).to_bytes(8, "big") and b3[40:42] == b"AB"
    assert ad.build({"type": "B3"}, 1)[32:40] != b"\x00" * 8            # blank = "now" in microseconds
    f = {x["name"]: x["value"] for x in ad.describe(b3)["fields"]}
    assert f["OrdCapRcvTs"] == "258"
    try:
        ad.build({"type": "B3", "fields": {"OrdCapRcvTs": "abc"}}, 1); assert False
    except ad.AdminDataError:
        pass


def test_g0_wraps_one_header_and_refuses_g0_in_g0():
    g = ad.build({"type": "G0", "nested": {"type": "E0", "fields": {"RouteData": "R1"}}}, 4)
    assert len(g) == 255 and g[127:129] == b"E0"
    d = ad.describe(g)
    assert d["nested"]["type"] == "E0"
    for bad in ({"type": "G0", "nested": {"type": "G0"}}, {"type": "G0", "nested": {"type": "RAW", "raw": "x"}}):
        try:
            ad.build(bad, 1); assert False, bad
        except ad.AdminDataError:
            pass
