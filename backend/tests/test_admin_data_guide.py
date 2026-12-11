"""The admin-data layouts must match the MMTP Expert Guide (CAP libpga 4.01.00 / hub 4.01.03.01) tables, field for field."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import admin_data as ad  # noqa: E402

GUIDE = json.load(open(os.path.join(os.path.dirname(__file__), "mmtp_guide_admin_tables.json"), encoding="utf-8"))


def test_every_guide_type_is_present_with_its_exact_size_and_fields():
    assert set(GUIDE) == {"E1", "E0", "M0", "A1", "A2", "G0", "B1", "B2", "B3", "B4", "B5", "RR"}
    for typ, g in GUIDE.items():
        lay = ad.DEFAULT_LAYOUTS[typ]
        assert lay["size"] == g["size"], typ
        have = {f["offset"]: (f["name"], f["length"]) for f in lay["fields"]}
        for off, ln, name in g["fields"]:
            assert off in have and have[off][1] == ln, f"{typ}.{name}@{off}: layout has {have.get(off)}"


def test_wire_checks_flag_the_rules_of_the_guide():
    ok = ad.describe(ad.build({"type": "M0", "fields": {"OnMember": "BRK00001"}}, 1))
    assert all(c["ok"] in (True, None) for c in ok["checks"])
    bad = bytearray(ad.build({"type": "M0"}, 1))
    bad[26:38] = b"139912345678"                                       # month 13
    assert any(c["ok"] is False and "SendTime" in c["text"] for c in ad.describe(bytes(bad))["checks"])
    short = ad.describe(ad.build({"type": "M0"}, 1)[:100])             # 100 bytes: M0 is exactly 128
    assert any(c["ok"] is False and "exactly 128" in c["text"] for c in short["checks"])
    unknown = ad.describe(b"ZZ" + b" " * 70)
    assert any(c["ok"] is False and "Unknown type" in c["text"] for c in unknown["checks"])
    assert any("option 6" in c["text"] for c in ad.describe(ad.build({"type": "B3"}, 1))["checks"])


def test_evidence_is_wire_for_m0_only_and_source_for_the_rest():
    assert ad.DEFAULT_LAYOUTS["M0"]["evidence"] == "wire"
    assert {k for k, v in ad.DEFAULT_LAYOUTS.items() if v["evidence"] == "source"} == set(GUIDE) - {"M0"}
