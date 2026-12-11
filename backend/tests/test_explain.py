"""Refusal / error explainer (app/explain.py + tools/hubd Go tables generated from the same JSON)."""
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "app"))
import explain  # noqa: E402

COUNTS = {"conx_nack": 7, "start_nack": 3, "dcnx": 10, "err_ind": 6}


def test_tables_are_complete():
    for kind, n in COUNTS.items():
        rows = explain.all_reasons()[kind]
        assert len(rows) == n
        assert len({r["code"] for r in rows}) == n
        for r in rows:
            assert r["name"] and r["meaning"] and r["hint"], (kind, r)


def test_start_nack_codes_match_the_hub():
    # the hub answers an unknown resume id with 3 (not 1); 1 means a start request is already in progress
    assert explain.explain("start_nack", 3)["name"] == "MESSAGE_ID_NOT_FOUND"
    assert explain.explain("start_nack", 1)["name"] == "START_REQUEST_IN_PROGRESS"


def test_unknown_code_and_kind():
    assert explain.explain("conx_nack", 99)["name"] == "UNKNOWN"
    with pytest.raises(ValueError):
        explain.explain("nope", 1)


def test_refusal_text_reads_as_a_sentence():
    t = explain.refusal_text("conx_nack", 4, "The hub refused the receiver login")
    assert t.startswith("The hub refused the receiver login: LAST_CONNECTION_TOO_RECENT (4) - ")
    assert "Wait a few seconds" in t
    assert "no reason" in explain.refusal_text("conx_nack", None, "x")


def test_go_tables_are_not_stale():
    """tools/hubd/mmtp/reasons_gen.go must be what scripts/gen_reasons.py makes from the JSON."""
    gen = os.path.join(HERE, "..", "..", "tools", "hubd", "scripts", "gen_reasons.py")
    if not os.path.exists(gen):
        pytest.skip("tools/ not present")
    r = subprocess.run([sys.executable, gen, "--check"], capture_output=True)
    assert r.returncode == 0, "run: python3 tools/hubd/scripts/gen_reasons.py"


def test_json_is_valid_and_has_only_known_kinds():
    d = json.load(open(os.path.join(HERE, "..", "app", "mmtp_service", "mmtp_reasons.json"), encoding="utf-8"))
    assert {k for k in d if not k.startswith("_")} - {"invalid_field_sub"} == set(COUNTS)
    assert [r["code"] for r in d["invalid_field_sub"]] == [1, 2, 3, 4, 5, 6, 7]
