"""RLC repeated records must not overlap their neighbours (A5: 15 x 56-byte index-component record)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import rlc_message_parser as r


def test_no_expanded_overlap_in_any_message():
    for code, e in r.MESSAGE_REGISTRY.items():
        fs = e["fields"]
        for i, f in enumerate(fs):
            for g in fs[i + 1:]:
                assert not (f.offset < g.offset + g.length and g.offset < f.offset + f.length * f.max_occurrences), (code, f.name, g.name)


def test_a5_record_roundtrip():
    st = r.get_message_structure("A5")
    rec = next(f for f in st if f.max_occurrences == 15)
    assert rec.length == 56
    vals = {k: "" for k in r.parse_message("A5", " " * 1000)}
    vals["ACapValIdxRecord[14]_ZTitValCaIdx_QMt15"] = "123456789012345"
    raw = r.build_message("A5", vals)
    assert len(raw) == 1000
    assert r.parse_message("A5", raw)["ACapValIdxRecord[14]_ZTitValCaIdx_QMt15"] == "123456789012345"
