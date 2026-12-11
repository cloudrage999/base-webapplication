"""RLC (public market-data) message parser/builder, built on the same recursive engine as the SLE parser.

Definitions come from rlc_definitions.py (generated from the NSC V900 RLC specification v2.0 by tools/rlc_extract.py).
A raw RLC message = 84-byte header + body (the body layout is selected by YMsgRLC, header bytes 23-24). Fields are
returned with the same flattened "Aggregate_Field[occurrence]" keys as SLE.
"""
from typing import Dict, List, Optional

import rlc_definitions as D
from sle_message_parser import FieldType, SLEFieldDefinition, SLEMessageParser

HEADER_SIZE = D.HEADER_SIZE
ADMIN_SIZE = 362


def _dedupe(fields: List[SLEFieldDefinition]) -> List[SLEFieldDefinition]:
    """Some specs list the same field twice at one level (RLC M1 carries the order block twice). Flat keys are built from names,
    so the second one would overwrite the first and lose its data: later duplicates become 'Name#2', 'Name#3'."""
    seen: Dict[str, int] = {}
    for fd in fields:
        if "filler" not in fd.name.lower():
            seen[fd.name] = seen.get(fd.name, 0) + 1
            if seen[fd.name] > 1:
                fd.name = f"{fd.name}#{seen[fd.name]}"
        if fd.aggregate_fields:
            _dedupe(fd.aggregate_fields)
    return fields


def _conv(f: dict, base: int) -> SLEFieldDefinition:
    ft = FieldType.NUMERIC if f.get("type") == "N" else FieldType.ALPHANUMERIC
    off = f["pos"] - 1 - base
    if f.get("agg"):
        kids = [_conv(c, f["pos"] - 1) for c in f["children"]]
        return SLEFieldDefinition(f["name"], off, f["length"], ft, f.get("desc", ""), True, kids, f["occ"])
    return SLEFieldDefinition(f["name"], off, f["length"], ft, f.get("desc", ""), False, None, f["occ"])


HEADER_FIELDS: List[SLEFieldDefinition] = [
    SLEFieldDefinition(h["name"], h["pos"] - 1, h["length"], FieldType.NUMERIC if h["type"] == "N" else FieldType.ALPHANUMERIC, h["desc"])
    for h in D.HEADER
]
def _fold_repeated_records(raw: List[dict]) -> List[dict]:
    """A repeated field whose expanded span would overlap the fields that follow it is really one repeated RECORD made of
    that field plus its followers (RLC A5: ACapValIdx + ZTitValCaIdx + Filler, 56 bytes x 15). The spec tags only the first
    with the occurrence count, so a stride of its own length would place occurrence 2 on top of the followers. Fold the whole
    record into one aggregate with the true stride."""
    out: List[dict] = []
    i = 0
    while i < len(raw):
        f = raw[i]
        occ = f.get("occ", 1)
        if occ > 1:
            span_end = f["pos"] + f["length"] * occ
            rest = raw[i + 1:]
            if any(g["pos"] < span_end for g in rest):
                after = [g for g in rest if g["pos"] >= span_end]
                members = [g for g in rest if g["pos"] < span_end]
                group_end = after[0]["pos"] if after else None
                if group_end and (group_end - f["pos"]) % occ == 0:
                    stride = (group_end - f["pos"]) // occ
                    kids = [dict(f, occ=1)] + members
                    rec = {"agg": True, "children": kids, "desc": f.get("desc", ""), "length": stride, "name": f["name"] + "Record",
                           "occ": occ, "pos": f["pos"], "type": "A"}
                    out.append(rec)
                    i += 1 + len(members)
                    continue
        out.append(f)
        i += 1
    return out


MESSAGE_REGISTRY: Dict[str, dict] = {}
for _code, _m in D.MESSAGES.items():
    body = _dedupe([_conv(f, 0) for f in _fold_repeated_records(_m["fields"])])
    for b in body:
        b.offset += HEADER_SIZE                  # body positions are relative to the end of the header
    max_body = _m["max"] or _m["length"] or 0
    for b in body:                                # repeated aggregates: the max length may exceed the plain end
        pass
    ent = {"code": _code, "title": _m["title"], "issuer": _m["issuer"], "min": _m["min"], "max": max_body,
           "fields": HEADER_FIELDS + body, "size": HEADER_SIZE + max_body}
    MESSAGE_REGISTRY[_code] = ent
MESSAGE_REGISTRY["A0"] = MESSAGE_REGISTRY["AO"]   # the spec prints the title with a letter O and the field with a zero


def get_message_structure(code: str) -> Optional[List[SLEFieldDefinition]]:
    e = MESSAGE_REGISTRY.get(code)
    return e["fields"] if e else None


def parse_message(code: str, raw: str) -> Optional[Dict[str, str]]:
    e = MESSAGE_REGISTRY.get(code)
    return SLEMessageParser.parse(raw, e["fields"]) if e else None


def build_message(code: str, values: Dict[str, str]) -> Optional[str]:
    e = MESSAGE_REGISTRY.get(code)
    return SLEMessageParser.build(values, e["fields"], e["size"]) if e else None


def locate(raw: str):
    """Find an RLC message in `raw` (with or without the 362-byte admin data). Returns (code, offset, fits_length) or None.
    `fits_length` is True when the length matches the structure (exact, or within min..max for variable messages)."""
    best = None
    for off in (0, ADMIN_SIZE):
        if len(raw) < off + HEADER_SIZE:
            continue
        code = raw[off + 22:off + 24]
        e = MESSAGE_REGISTRY.get(code)
        if not e:
            continue
        n = len(raw) - off
        lo = HEADER_SIZE + (e["min"] or e["max"])
        fits = lo <= n <= e["size"] + 2 and (e["min"] is not None or n >= e["size"] - 2)
        if n <= e["size"] + 2 and (best is None or (fits and not best[2])):
            best = (code, off, fits)
    return best
