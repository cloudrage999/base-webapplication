"""Filler/reserved fields are parsed AND built for every SLE and RLC message type (they used to be dropped)."""
import os, sys, string
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
import pytest
import sle_message_parser as sle
import rlc_message_parser as rlc
from routers import msggen

SLE_TYPES = sorted(sle.MESSAGE_REGISTRY)
RLC_TYPES = sorted(rlc.MESSAGE_REGISTRY)


def _raw(n):
    alpha = string.ascii_uppercase + string.digits
    return "".join(alpha[i % len(alpha)] for i in range(n))


def _fields_of(fam, t):
    if fam == "SLE":
        st = sle.get_message_structure(t)
        if t in ("0001", "0002"):
            st = sle.SLE0001_0002_FIELDS_WITH_CROSS
        return st, msggen._Sle.size(t)
    e = rlc.MESSAGE_REGISTRY[t]
    return e["fields"], e["size"]


@pytest.mark.parametrize("fam,t", [("SLE", t) for t in SLE_TYPES] + [("RLC", t) for t in RLC_TYPES])
def test_fillers_parsed_and_roundtrip(fam, t):
    fields, size = _fields_of(fam, t)
    assert size
    raw = _raw(size)
    vals = sle.SLEMessageParser.parse(raw, fields)
    leaves = msggen._Sle.fields(t) if fam == "SLE" else msggen._Rlc.fields(t)
    fill = [l for l in leaves if l["filler"]]
    for l in fill:
        assert l["key"] in vals, (t, l["key"])
        assert vals[l["key"]] == raw[l["offset"]:l["offset"] + l["length"]]     # the real bytes, not blanks
    rebuilt = sle.SLEMessageParser.build(vals, fields, size)
    covered = [0] * size
    for l in leaves:
        for i in range(l["offset"], min(size, l["offset"] + l["length"])):
            covered[i] += 1          # a few specs REDEFINE an area (overlapping fields): only bytes owned by one field must round-trip
    bad = [i for i in range(size) if covered[i] == 1 and rebuilt[i] != raw[i]]
    assert not bad, (fam, t, bad[:10])


def test_at_least_one_message_has_fillers():
    assert any(l["filler"] for t in SLE_TYPES for l in msggen._Sle.fields(t))
    assert any(l["filler"] for t in RLC_TYPES for l in msggen._Rlc.fields(t))
