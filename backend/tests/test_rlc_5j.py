"""RLC 5J: QTotCap.QMt is 18 bytes and XTickPdr 2 bytes (current hub/CAP code); the total length is unchanged."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import rlc_message_parser as R


def test_5j_layout_moved_but_same_total():
    ent = R.MESSAGE_REGISTRY["5J"]
    top = {f.name: f for f in ent["fields"]}
    q = top["QTotCap"]
    kids = {c.name: c for c in q.aggregate_fields}
    assert (q.offset - R.HEADER_SIZE, q.length) == (110, 19)
    assert kids["IFt"].length == 1 and kids["QMt"].length == 18
    assert (top["XTickPdr"].offset - R.HEADER_SIZE, top["XTickPdr"].length) == (129, 2)
    assert (top["XTickPdrApl"].offset - R.HEADER_SIZE, top["XTickPdrApl"].length) == (131, 7)
    assert top["ZTitMoyEhgMS"].offset - R.HEADER_SIZE == 138            # everything after is where it was
    assert ent["size"] == R.HEADER_SIZE + 226


def test_5j_build_and_parse_roundtrip():
    vals = {"QTotCap_IFt": "2", "QTotCap_QMt": "123456789012345678", "XTickPdr": "12", "XTickPdrApl": "0000345", "ZTotTran": "000000000007"}
    raw = R.build_message("5J", vals)
    assert len(raw) == R.MESSAGE_REGISTRY["5J"]["size"] == 84 + 226
    assert raw[110 + 84:110 + 84 + 19] == "2123456789012345678"
    assert raw[129 + 84:131 + 84] == "12" and raw[131 + 84:138 + 84] == "0000345"
    back = R.parse_message("5J", raw)
    assert back["QTotCap_QMt"] == "123456789012345678" and back["XTickPdr"] == "12" and back["XTickPdrApl"] == "0000345"
