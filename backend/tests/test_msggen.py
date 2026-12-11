import os, sys, asyncio
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
os.environ.setdefault("JWT_SECRET", "x")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from routers import msggen as G


def run(c): return asyncio.run(c)


def test_every_sle_type_builds_with_zero_defaults_and_space_admin():
    cat = run(G.catalog({}))
    sle = next(f for f in cat["families"] if f["id"] == "SLE")
    assert sle["available"] and len(sle["messages"]) >= 15
    for m in sle["messages"]:
        t = run(G.template("SLE", m["type"], {}))
        assert t["fields"] and all(v.strip("0") == "" or k == "CFon" or (k == "ISensOM" and v in "AV2") or (k == "ZProdCpsTran" and v == "01") for k, v in t["defaults"].items())   # the template sets the side and the underlying count
        out = run(G.build({"family": "SLE", "message_type": m["type"], "values": {}}, {}))
        assert out["raw"][:362] == " " * 362 and out["total_length"] == 362 + out["app_length"]
        assert out["app_data"][16:20] == m["type"]


def test_user_values_override_and_pad():
    out = run(G.build({"family": "SLE", "message_type": "0001", "values": {"ISensOM": "A", "QTitTotOM": "000000000100"}}, {}))
    assert out["app_data"][46] == "A" and out["app_data"][47:59] == "000000000100"


def test_rlc_every_type_builds_and_roundtrips():
    cat = run(G.catalog({}))
    rl = next(f for f in cat["families"] if f["id"] == "RLC")
    assert rl["available"] and len(rl["messages"]) == 33
    for m in rl["messages"]:
        out = run(G.build({"family": "RLC", "message_type": m["type"], "values": {}}, {}))
        assert out["raw"][:362] == " " * 362 and out["app_length"] == m["size"]["size"]
        assert out["app_data"][22:24] == m["type"]
        res = run(G.parse({"text": out["raw"]}, {}))["messages"][0]
        assert res["family"] == "RLC" and res["message_type"] == m["type"] and res["admin_data"] == 362, m["type"]


def test_rlc_values_roundtrip_nested_and_repeated():
    vals = {"QTitTran": "000000000042", "PTran_IFt": "2", "PTran_QMt": "0000000001234"}
    out = run(G.build({"family": "RLC", "message_type": "01", "values": vals}, {}))
    p = run(G.parse({"text": out["app_data"]}, {}))["messages"][0]       # without admin data too
    got = {f["key"]: f["value"] for f in p["fields"]}
    assert p["admin_data"] == 0 and got["QTitTran"] == "000000000042" and got["PTran_QMt"] == "0000000001234"
    out = run(G.build({"family": "RLC", "message_type": "04", "values": {"AMeLim[5]_ZOrdMeOf": "0007"}}, {}))
    got = {f["key"]: f["value"] for f in run(G.parse({"text": out["raw"]}, {}))["messages"][0]["fields"]}
    assert got["AMeLim[5]_ZOrdMeOf"] == "0007" and got["AMeLim[0]_ZOrdMeOf"] == "0000"


def test_sle_still_detected_and_garbage_rejected():
    out = run(G.build({"family": "SLE", "message_type": "0001", "values": {}}, {}))
    assert run(G.parse({"text": out["raw"]}, {}))["messages"][0]["family"] == "SLE"
    assert run(G.parse({"text": "hello world"}, {}))["messages"][0]["family"] is None


def test_parse_reports_line_position_not_message_length():
    """Regression (hotfix-20 analysis B): SLE lines used to report their length as the line number."""
    a = run(G.build({"family": "SLE", "message_type": "0001", "values": {}}, {}))["raw"]
    b = run(G.build({"family": "SLE", "message_type": "0002", "values": {}}, {}))["raw"]
    out = run(G.parse({"text": "\n".join([a, "garbage", b, a])}, {}))["messages"]
    assert [m["line"] for m in out] == [1, 2, 3, 4]


def test_parse_detects_family_with_and_without_the_admin_area():
    for fam, typ in (("SLE", "0001"), ("SLE", "0172"), ("RLC", "5J"), ("RLC", "02"), ("RLC", "01")):
        out = run(G.build({"family": fam, "message_type": typ, "values": {}}, {}))
        for text, adm in ((out["raw"], 362), (out["app_data"], 0)):
            m = run(G.parse({"text": text}, {}))["messages"][0]
            assert (m["family"], m["message_type"], m["admin_data"]) == (fam, typ, adm), (fam, typ, adm, m["family"], m["message_type"])
