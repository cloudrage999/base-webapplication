"""Advanced message generator: build ANY supported message (family -> type -> fields) with every field defaulting to zero.

A "family" is a message catalogue (SLE today; RLC plugs in the same way once its specification is available -- see
`FAMILIES`). A built message is  362-byte admin data (spaces only)  +  the family's application data.
"""
import json
from typing import Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException

from auth import get_current_user
import sle_message_parser as sle
import rlc_message_parser as rlc
from sle_message_parser import FieldType, SLEFieldDefinition

router = APIRouter()
ADMIN_DATA_SIZE = 362
DELIM = sle.SLEMessageParser.DELIMITER

SLE_TITLES = {
    "0001": "Order Entry", "0002": "Order Modification", "0003": "Order Cancellation", "0065": "Subscriber Status",
    "0100": "Market State Change", "0101": "Group State Change Notice", "0102": "Group Interruption Notice",
    "0103": "Trade Creation Notice", "0105": "Execution Notice", "0106": "Instrument State Change",
    "0138": "Order Elimination", "0144": "Error Message after Request", "0182": "Error Message without Request",
    "0147": "Error Message for PAM Supervisor", "0172": "Confirmation of Order",
    "0175": "Confirmation of Global Cancellation", "0181": "Confirmation of Global Cancellation from Broker",
}


# Repeating fields that are two halves of ONE list (a flag per limit and the limit itself): one counter drives both.
_LINKED = {("RLC", "04"): ["ITabModMeLim", "AMeLim"], ("RLC", "52"): ["CProdCpsProdYCbn", "AKProdCpsProdYCbn"], ("RLC", "53"): ["CProdCpsProdYCbn", "AKProdCpsProdYCbn"]}


def _share_counts(fam: str, t: str, repeats: Optional[Dict[str, int]]) -> Optional[Dict[str, int]]:
    if repeats is None:
        return None
    out = dict(repeats)
    for names in (_LINKED.get((fam, t)) or []) and [_LINKED[(fam, t)]]:
        n = next((int(repeats[k]) for k in names if repeats.get(k)), None)
        if n:
            for k in names:
                out[k] = n
    return out


def _merge_groups(fam: str, t: str, groups: List[dict]) -> List[dict]:
    names = _LINKED.get((fam, t))
    if not names:
        return [{**g, "names": [g["name"]]} for g in groups]
    first = next((g for g in groups if g["name"] in names), None)
    rest = [{**g, "names": [g["name"]]} for g in groups if g["name"] not in names]
    return ([{**first, "names": [g["name"] for g in groups if g["name"] in names], "description": first["description"]}] if first else []) + rest


def _leaves(fields: List[SLEFieldDefinition], path: List[str], base: int, out: List[dict], repeats: Optional[Dict[str, int]] = None, groups: Optional[List[dict]] = None):
    """Flattens a structure into leaf fields. `repeats` (None = all occurrences, as a parsed message needs) says how many times each repeating
    field is present in a message being BUILT (default 1); `groups` collects what can repeat so the screen can offer a counter for it."""
    for f in fields:
        if f.max_occurrences > 1 and repeats is not None:
            occ = max(1, min(f.max_occurrences, int(repeats.get(f.name) or 1)))
            if groups is not None and not path:
                groups.append({"name": f.name, "description": f.description, "max": f.max_occurrences, "count": occ, "offset": f.offset, "length": f.length})
        else:
            occ = f.max_occurrences if f.max_occurrences > 1 else 1
        for o in range(occ):
            name = f"{f.name}[{o}]" if f.max_occurrences > 1 else f.name
            off = base + f.offset + o * (f.length if f.max_occurrences > 1 else 0)
            p = path + [name]
            if f.is_aggregate and f.aggregate_fields:
                _leaves(f.aggregate_fields, p, off, out, repeats, groups)
            else:
                filler = "filler" in f.name.lower()
                if filler:                                    # same key rule as SLEMessageParser.leaf_key: Filler@<absolute offset>
                    p = path + [f"{name}@{off}"]
                out.append({"key": DELIM.join(p), "name": f.name, "filler": filler, "group": DELIM.join(path), "offset": off, "length": f.length,
                            "type": "numeric" if f.field_type == FieldType.NUMERIC else "alphanumeric",
                            "description": f.description})


class _Sle:
    id, label = "SLE", "SLE"

    @staticmethod
    def messages() -> List[dict]:
        return [{"type": t, "title": SLE_TITLES.get(t, ""), "size": (sle.get_message_size_info(t) or {})} for t in sorted(sle.MESSAGE_REGISTRY)]

    @staticmethod
    def structure(t: str, side: Optional[str] = None):
        structure = sle.get_message_structure(t)
        if t in ("0001", "0002"):
            # a plain A / V order has no sell-side block: the 11 *_cross fields exist only for a cross order (side '2'); side=None = every field (parsing)
            structure = sle.SLE0001_0002_FIELDS_WITH_CROSS if side is None or str(side) == "2" else sle.SLE0001_0002.FIELDS
        if not structure:
            raise KeyError(t)
        return structure

    @staticmethod
    def fields(t: str, side: Optional[str] = None, repeats: Optional[Dict[str, int]] = None, groups: Optional[List[dict]] = None) -> List[dict]:
        out: List[dict] = []
        _leaves(_Sle.structure(t, side), [], 0, out, _share_counts("SLE", t, repeats), groups)
        return out

    @staticmethod
    def cut(t: str, side: Optional[str], groups: List[dict]) -> Optional[int]:
        """Length of the message when it is shorter than the registry's maximum: a plain A/V order stops before the sell block, and a message whose
        repeating group comes last (0103 / 0105: up to 40 underlyings) is exactly as long as the occurrences it holds."""
        if t in ("0001", "0002"):
            return max(f.offset + f.length for f in sle.SLE0001_0002.FIELDS) if side is not None and str(side) != "2" else None
        end = max(f.offset + f.length * max(1, f.max_occurrences) for f in sle.get_message_structure(t))
        for g in groups:
            if g["offset"] + g["max"] * g["length"] >= end:
                return g["offset"] + g["count"] * g["length"]
        return None

    @staticmethod
    def linked(t: str, groups: List[dict]) -> Dict[str, str]:
        """A "number of ..." field that has to follow the count of a repeating group."""
        return {"ZProdCpsTran": str(g["count"]).zfill(2) for g in groups if g["name"] == "AdonProdCpsTran"} if t in ("0103", "0105") else {}

    @staticmethod
    def size(t: str) -> int:
        info = sle.get_message_size_info(t) or {}
        return info.get("max_size") or info.get("size") or 0

    @staticmethod
    def build(t: str, values: Dict[str, str]) -> str:
        return sle.build_message(t, values) or ""


class _Rlc:
    id, label = "RLC", "RLC"

    @staticmethod
    def messages() -> List[dict]:
        out = []
        for code in sorted(k for k in rlc.MESSAGE_REGISTRY if k != "A0"):
            e = rlc.MESSAGE_REGISTRY[code]
            out.append({"type": code, "title": e["title"], "size": {"size": e["size"], "min_size": (e["min"] or 0) + rlc.HEADER_SIZE if e["min"] else None, "max_size": e["size"]}, "issuer": e["issuer"]})
        return out

    @staticmethod
    def fields(t: str, side: Optional[str] = None, repeats: Optional[Dict[str, int]] = None, groups: Optional[List[dict]] = None) -> List[dict]:
        structure = rlc.get_message_structure(t)
        if not structure:
            raise KeyError(t)
        out: List[dict] = []
        _leaves(structure, [], 0, out, _share_counts("RLC", t, repeats), groups)
        return out

    @staticmethod
    def cut(t: str, side: Optional[str], groups: List[dict]) -> Optional[int]:
        return None              # RLC messages have a fixed layout: unused occurrences stay blank, the length does not change

    @staticmethod
    def linked(t: str, groups: List[dict]) -> Dict[str, str]:
        return {}

    @staticmethod
    def size(t: str) -> int:
        return rlc.MESSAGE_REGISTRY[t]["size"]

    @staticmethod
    def build(t: str, values: Dict[str, str]) -> str:
        return rlc.build_message(t, values) or ""


FAMILIES = {"SLE": _Sle, "RLC": _Rlc}
FAMILY_LABELS = [("SLE", "SLE"), ("RLC", "RLC")]


def defaults(t_family, t: str, side: Optional[str] = None, repeats: Optional[Dict[str, int]] = None) -> Dict[str, str]:
    groups: List[dict] = []
    d = {f["key"]: "0" * f["length"] for f in t_family.fields(t, side, repeats, groups)}
    for k in d:                                    # the function code identifies the message: keep it right
        if k == "CFon" or (k == "YMsgRLC" and t_family is _Rlc):
            d[k] = t
    if t in ("0001", "0002") and t_family is _Sle and "ISensOM" in d:
        d["ISensOM"] = side if side in ("A", "V", "2") else "A"          # the side chosen on the screen (a cross order is '2')
    for k, v in t_family.linked(t, groups).items():
        if k in d:
            d[k] = v
    return d


def _spec_side_repeats(side, repeats):
    """Side ('A' / 'V' / '2'; MIX is a mixture of A and V, so its fields are those of A) and repeat counts from a query string or a request body."""
    sd = str(side or "A").upper()
    sd = sd if sd in ("A", "V", "2") else "A"
    rp: Dict[str, int] = {}
    if isinstance(repeats, str) and repeats.strip():
        try:
            repeats = json.loads(repeats)
        except ValueError:
            raise HTTPException(status_code=400, detail="repeats must be JSON like {\"AdonProdCpsTran\": 5}")
    for k, v in (repeats or {}).items():
        try:
            rp[str(k)] = max(1, int(v))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"the repeat count of {k} must be a number")
    return sd, rp


@router.get("/api/msggen/catalog")
async def catalog(current_user: dict = Depends(get_current_user)):
    fams = []
    for fid, label in FAMILY_LABELS:
        prov = FAMILIES.get(fid)
        fams.append({"id": fid, "label": label, "available": bool(prov), "messages": prov.messages() if prov else []})
    return {"admin_data_size": ADMIN_DATA_SIZE, "families": fams}


@router.get("/api/msggen/template/{family}/{message_type}")
async def template(family: str, message_type: str, side: str = "A", repeats: str = "", current_user: dict = Depends(get_current_user)):
    prov = FAMILIES.get(family.upper())
    if not prov:
        raise HTTPException(status_code=404, detail=f"{family} messages are not available yet")
    sd, rp = _spec_side_repeats(side, repeats)
    groups: List[dict] = []
    try:
        fields = prov.fields(message_type, sd, rp, groups)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown {family} message type {message_type}")
    cut = prov.cut(message_type, sd, groups)
    groups = _merge_groups(family.upper(), message_type, groups)
    return {"family": family.upper(), "message_type": message_type, "size": cut or prov.size(message_type), "side": sd if message_type in ("0001", "0002") and family.upper() == "SLE" else None,
            "admin_data_size": ADMIN_DATA_SIZE, "fields": fields, "defaults": defaults(prov, message_type, sd, rp), "groups": groups}


@router.post("/api/msggen/build")
async def build(spec: dict, current_user: dict = Depends(get_current_user)):
    prov = FAMILIES.get(str(spec.get("family", "")).upper())
    mt = str(spec.get("message_type", ""))
    if not prov:
        raise HTTPException(status_code=404, detail="family not available")
    sd, rp = _spec_side_repeats(spec.get("side"), spec.get("repeats"))
    if "side" not in spec:
        sd = None                       # a caller that says nothing about the side gets every field, as before
    rpa: Optional[Dict[str, int]] = rp if "repeats" in spec else None          # ... and every occurrence of a repeating field
    groups: List[dict] = []
    try:
        prov.fields(mt, sd, rpa, groups)
        base = defaults(prov, mt, sd, rpa)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown message type {mt}")
    vals = {k: str(v) for k, v in (spec.get("values") or {}).items() if k in base}
    app_data = prov.build(mt, {**base, **vals})
    cut = prov.cut(mt, sd, groups)
    if cut:
        app_data = app_data[:cut]            # a plain order stops before the sell block; a trailing repeating group ends the message
    return {"admin_data": " " * ADMIN_DATA_SIZE, "app_data": app_data, "raw": " " * ADMIN_DATA_SIZE + app_data,
            "app_length": len(app_data), "total_length": ADMIN_DATA_SIZE + len(app_data)}


def _describe(prov, t: str, values: Dict[str, str]) -> List[dict]:
    rows = []
    for f in prov.fields(t):
        if f["key"] in values:
            rows.append({**f, "value": values[f["key"]]})
    return rows


@router.post("/api/msggen/parse")
async def parse(spec: dict, current_user: dict = Depends(get_current_user)):
    """Parse pasted / loaded text: one message per line, SLE or RLC (auto-detected), with or without the 362-byte admin data."""
    text = str(spec.get("text", ""))
    if len(text) > 400_000:
        raise HTTPException(status_code=413, detail="text too large")
    lines = [l.rstrip("\r\n") for l in text.split("\n") if l.strip()]
    if len(lines) > 200:
        raise HTTPException(status_code=400, detail="at most 200 messages per request")
    results = []
    for n, line in enumerate(lines, 1):
        hit = rlc.locate(line)
        sle_hit = None
        for off in (ADMIN_DATA_SIZE, 0):
            if len(line) >= off + 20 and line[off + 16:off + 20] in sle.MESSAGE_REGISTRY:
                info = sle.get_message_size_info(line[off + 16:off + 20]) or {}
                mlen = len(line) - off
                lo, hi = info.get("min_size") or info.get("size") or 0, info.get("max_size") or info.get("size") or 10 ** 6
                sle_hit = (line[off + 16:off + 20], off, lo <= mlen <= hi)
                break
        if hit and sle_hit and sle_hit[2] and not hit[2]:
            hit = None
        if sle_hit and hit and hit[2] and not sle_hit[2]:
            sle_hit = None
        if hit:
            code, off = hit[0], hit[1]
            msg = line[off:]
            vals = rlc.parse_message(code, msg)
            e = rlc.MESSAGE_REGISTRY[code]
            results.append({"line": n, "family": "RLC", "message_type": e["code"], "title": e["title"], "admin_data": off, "length": len(msg),
                            "fields": _describe(_Rlc, e["code"], vals or {})})
            continue
        if sle_hit:
            t, off = sle_hit[0], sle_hit[1]
            msg = line[off:]
            vals = sle.parse_message(t, msg)
            results.append({"line": n, "family": "SLE", "message_type": t, "title": SLE_TITLES.get(t, ""), "admin_data": off, "length": len(msg),
                            "fields": _describe(_Sle, t, vals or {})})
        else:
            results.append({"line": n, "family": None, "message_type": None, "title": "", "admin_data": 0, "length": len(line), "fields": [],
                            "error": "Not recognised as an SLE or RLC message"})
    return {"messages": results}
