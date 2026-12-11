"""MMTP "admin data": the envelope that travels in front of every DATA-MSG body.

Sources: the MMTP API developer guide v2.14 (E0 / M0 / A1 names), and - for every byte offset - "Admin Data in MMTP" (analysis of the
test-hub-simulation HUB source: libpga 4.01.03.01, protocol 2.17) plus the constants of MMTPx64Port_SessionConfig.h
(ADMIN_*_SIZE).  Together they define 12 envelope types with FIXED sizes; a block whose tag is known but whose size is not exactly the
type's size makes the hub answer ERR-IND InvalidField/6 and drop the session, so sizes here are strict.

    DATA-MSG = STX LEN TYPE SEQNB ADMINLEN(4) DATALEN(4) | ADMIN DATA (0..256) | APPLICATION DATA (0..9500) | ETX

ASCII family   E1 64 | E0 72 | A1 128 | A2 128 | M0 128 | G0 255 (wraps another block)
Binary family  B1 128 (deprecated) | B2 128 | B3 59 | B4 95 | B5 60 | RR 22  -  numbers are BIG-ENDIAN (htonl / htonll), ids are ASCII.
               The hub only accepts/produces B3 (in) and B4 (out) when option #6 of CONX-REQ (BinAdminDataAllowed) was negotiated.

M0 is the one proven on the wire by this application (type, MsgId@2, SendTime@26, member/broker@67) and stays the default
("Automatic"); every other layout comes from the hub source and has NOT been run against a live hub by us (``verified`` False,
``documented`` True).  Offsets can still be corrected without a code change (System Configuration -> MMTP_ADMIN_LAYOUTS, JSON) and
any block can be typed byte-for-byte in "raw" mode.

Nothing here talks to the hub; it only builds / describes bytes.  Sending is done by the sender (mmtp_service) or hubd.
"""
from __future__ import annotations

import copy
import json
import re
import struct
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

ADMIN_MAX = 256            # FIELD_SIZE_ADMIN: the longest admin block the protocol accepts
MSGID_LEN = 24
SENDTIME_LEN = 12          # MMDDHHmmsscc

# encodings: a = ASCII (space padded) | i32 / u32 / i64 / u16 = big-endian binary
_INT = {"i32": (">i", 4), "u32": (">I", 4), "i64": (">q", 8), "u16": (">H", 2)}


def _f(name, off, ln, help="", enc="a", auto=""):
    return {"name": name, "offset": off, "length": ln, "enc": enc, "auto": auto, "help": help, "assumed": False}


def _head(extra_ts=True):
    out = [_f("Type", 0, 2, "Envelope type tag (2 ASCII characters)", auto="type"),
           _f("MsgId", 2, MSGID_LEN, "24-character message id. Filled per message: a counter that is unique inside the session", auto="msgid")]
    return out


_T = "MMDDHHMNSScc"
_SEND = lambda off=26: _f("SendTime", off, 12, f"Send time {_T}; filled when the message is sent", auto="sendtime")
_RCPT = lambda off: _f("ReceiptTime", off, 12, f"Receipt time {_T}; filled by the receiving side, blank when you send")
_DLV = lambda off: _f("DeliveryTimeOut", off, 6, "Delivery time-out HHMMSS (time-to-live); blank = none")
_FILL = lambda off, ln: _f("Filler", off, ln, "Padding; spaces")

# (title, size, family, direction/role text, who may send it, hub notes, fields)
_DEFS: Dict[str, Dict[str, Any]] = {
    "E1": {"title": "E1 - external header, minimal", "size": 64, "family": "ascii", "status": "ok",
           "role": "Id and times only. The simplest header; the hub extracts no routing field from it (defaults: public domain, no destination). Used by the hub's own test tools.",
           "fields": _head() + [_SEND(), _RCPT(38), _DLV(50), _FILL(56, 8)]},
    "E0": {"title": "E0 - external header with routing data", "size": 72, "family": "ascii", "status": "ok",
           "role": "The default outbound header of the hub plug-out. RouteData becomes the hub's technical routing field R_DATA. A client sends it to a plug-in whose HeaderType allows E0.",
           "fields": _head() + [_SEND(), _RCPT(38), _DLV(50),
                                _f("RouteData", 56, 11, "11 characters that steer the message inside the hub (R_DATA): what your hub administrator configured for your subscriber / message group"),
                                _FILL(67, 5)]},
    "A1": {"title": "A1 - application header (destination)", "size": 128, "family": "ascii", "status": "ok",
           "role": "Carries the destination (SubsId / MemberId / Domain / Dest), a per-subscriber sequence, the service time and the message class. In replies ServTime (@107) is the NSC response time.",
           "fields": _head() + [_SEND(), _RCPT(38), _DLV(50),
                                _f("ReceiveTime", 56, 12, f"Receive time {_T}"),
                                _f("SubsId", 68, 11, "Destination subscriber"), _f("MemberId", 79, 8, "Destination member"),
                                _f("Domain", 87, 1, "P = public, M = member, S = subscriber"), _f("Dest", 88, 11, "Destination"),
                                _f("SubsSeq", 99, 8, "Per-subscriber sequence number (digits)"), _f("ServTime", 107, 6, "Service time HHMMSS (digits); the NSC response time in A1 replies"),
                                _f("ClassId", 113, 4, "Message class id"), _FILL(117, 11)]},
    "A2": {"title": "A2 - application header with sender override", "size": 128, "family": "ascii", "status": "ok",
           "role": "Like A1 but with \"on behalf of\" sender fields: when OnSubscriber / OnMember are set the hub uses them instead of the connection's identity.",
           "fields": _head() + [_SEND(), _RCPT(38), _DLV(50), _f("ReceiveTime", 56, 12, f"Receive time {_T}"),
                                _f("OnSubscriber", 68, 11, "Sender subscriber override"), _f("OnMember", 79, 8, "Sender member override"),
                                _f("OnMsgId", 87, 24, "Id of the message this one answers"), _f("Domain", 111, 1, "P / M / S"),
                                _f("Dest", 112, 11, "Destination"), _FILL(123, 5)]},
    "M0": {"title": "M0 - member header (what this application sends)", "size": 128, "family": "ascii", "status": "ok", "verified": True,
           "role": "Member-level header: OnMember names the member the message is sent for (the order's broker). One of the three types the hub's access-control check understands (M0, B3, G0).",
           "fields": _head() + [_SEND(), _RCPT(38), _DLV(50),
                                _f("RouteData", 56, 11, "Routing data (R_DATA)"),
                                _f("OnMember", 67, 8, "Member / broker the message is sent on behalf of (this application fills it from the order's broker field)"),
                                _f("Domain", 75, 1, "P / M / S"), _f("Dest", 76, 11, "Destination"), _FILL(87, 41)]},
    "G0": {"title": "G0 - gateway envelope (wraps another header)", "size": 255, "family": "nested", "status": "ok",
           "role": "Wraps a whole original admin block (128 bytes at offset 127) with the real sender, class, destination and a hop counter. Used for hub-to-hub chaining and replaying stored traffic. A G0 inside a G0 is rejected.",
           "fields": _head() + [_SEND(), _RCPT(38),
                                _f("OnSubscriber", 50, 11, "Real sender subscriber"), _f("OnMember", 61, 8, "Real sender member"),
                                _f("Domain", 69, 1, "P / M / S"), _f("ClassId", 70, 4, "Message class id"), _f("Dest", 74, 11, "Destination"),
                                _f("NbHop", 85, 1, "Hop counter / time to live (one digit)"), _f("ReceiveTime", 86, 12, f"Receive time {_T}"),
                                _FILL(98, 29), _f("Ett", 127, 128, "Embedded original admin block (its own 2-character tag), zero padded - built from the nested type below", enc="nested")]},
    "B1": {"title": "B1 - first binary header (deprecated)", "size": 128, "family": "binary", "status": "deprecated",
           "role": "Deprecated since 2007-11 (replaced by B2). Still parsed and producible by the hub.",
           "fields": _head() + [_SEND(), _f("OrigMsgId", 38, 24, "Id of the request answered"), _f("SubsId", 62, 11, "Subscriber"), _f("MemberId", 73, 8, "Member"),
                                _f("Domain", 81, 1, "P / M / S"), _f("ProcessName", 82, 6, "Process name"),
                                _f("HubRcvTs", 88, 8, "Hub receive timestamp (microseconds)", "i64"), _f("HipRcvTs", 96, 8, "HIP receive timestamp (microseconds)", "i64"),
                                _f("HubSrvTime", 104, 4, "Hub service time", "u32"), _f("NscSrvTime", 108, 4, "NSC service time", "u32"),
                                _f("OfmTs", 112, 8, "OFM timestamp (microseconds)", "i64"), _f("TransId", 120, 4, "Transaction id", "u32"), _f("CommitNum", 124, 4, "Commit number", "u32")]},
    "B2": {"title": "B2 - NSC answer (binary)", "size": 128, "family": "binary", "status": "ok",
           "role": "Header of replies coming from the NSC back-end: echoes the request id, adds the NSC transaction / commit numbers and the timing chain. Hub-side; clients normally only receive it.",
           "fields": _head() + [_f("OrigMsgId", 26, 24, "MsgId of the request answered"), _f("ProcName", 50, 6, "NSC process that handled the request"),
                                _f("TransId", 56, 4, "NSC writer transaction id", "i32"), _f("CommitNum", 60, 4, "NSC writer commit number", "i32"),
                                _f("OrdCapRcvTs", 64, 8, "Order received at CAP (microseconds)", "i64"), _f("OrdHubRcvTs", 72, 8, "Order received at hub (microseconds)", "i64"),
                                _f("OrdNscRcvTs", 80, 8, "Order received at NSC (microseconds)", "i64"), _f("OrdNscProTs", 88, 8, "Order processed at NSC (microseconds)", "i64"),
                                _f("OrdHubLat", 96, 4, "Hub latency", "i32"), _f("OrdNscLat", 100, 4, "NSC latency", "i32"),
                                _f("SubsId", 104, 11, "Subscriber that sent the order"), _f("MemberId", 115, 8, "Member"), _f("Domain", 123, 1, "P / M / S"), _FILL(124, 4)]},
    "B3": {"title": "B3 - client to hub (binary, 59 bytes)", "size": 59, "family": "binary", "status": "needs-negotiation",
           "role": "The header the hub plug-in REQUIRES once binary admin data is negotiated (CONX-REQ option #6 = 1 and BinAdminDataAllowed on the hub). Its only timestamp is OrdCapRcvTs, the CAP receive time. One of the three types the access-control check understands.",
           "fields": _head() + [_f("ThrottleFlag", 26, 1, "Throttle flag (one character)"), _FILL(27, 5),
                                _f("OrdCapRcvTs", 32, 8, "Time the order was received at the CAP, microseconds since 1970 (blank = now)", "i64", auto="now_us"),
                                _f("MemberId", 40, 8, "Member the message is sent for"), _f("RouteData", 48, 11, "Routing data (R_DATA)")]},
    "B4": {"title": "B4 - hub to client (binary, 95 bytes)", "size": 95, "family": "binary", "status": "output-only",
           "role": "What the hub plug-out sends back once binary admin data is negotiated: the whole timing chain of an order. Normally produced by the hub, not by a client.",
           "fields": _head() + [_FILL(26, 6),
                                _f("OrdCapRcvTs", 32, 8, "Order received at CAP (microseconds)", "i64"), _f("OrdHubRcvTs", 40, 8, "Order received at hub (microseconds)", "i64"),
                                _f("OrdNscRcvTs", 48, 8, "Order received at NSC (microseconds)", "i64"), _f("AckHubRcvTs", 56, 8, "Ack received at hub (microseconds)", "i64"),
                                _f("OrdHubLat", 64, 4, "Hub latency", "i32"), _f("OrdNscLat", 68, 4, "NSC latency", "i32"), _f("AckHubLat", 72, 4, "Ack hub latency", "i32"),
                                _f("MemberId", 76, 8, "Member"), _f("RouteData", 84, 11, "Routing data")]},
    "B5": {"title": "B5 - timestamp differences (binary, 60 bytes)", "size": 60, "family": "binary", "status": "output-only",
           "role": "Differences rather than absolute times. Built by the hub on output; no inbound handling beyond parsing.",
           "fields": _head() + [_FILL(26, 6),
                                _f("DifNscProTs", 32, 8, "Difference NSC processing timestamp", "i64"), _f("DifNscSndTs", 40, 8, "Difference NSC send timestamp", "i64"),
                                _f("DifHubRcvTs", 48, 8, "Difference hub receive timestamp", "i64"), _f("DiffHubLat", 56, 4, "Hub latency", "i32")]},
    "RR": {"title": "RR - compact binary (22 bytes)", "size": 22, "family": "binary", "status": "rare",
           "role": "Pure binary, no MsgId. Parsed and encoded by libpga but never produced by the hub in the analysed code.",
           "fields": [_f("Type", 0, 2, "Envelope type tag", auto="type"), _f("RelativeNumber", 2, 4, "Relative number", "i32"), _f("Timestamp", 6, 4, "Timestamp", "i32"),
                      _f("TD", 10, 2, "TD", "u16"), _f("SpfId", 12, 8, "SPF id"), _f("TypeTD", 20, 2, "TD type")]},
}

# What the MMTP Expert Guide (CAP libpga 4.01.00, hub 4.01.03.01) says about each type, hop by hop. The offsets and sizes above match its
# tables field for field (tests/test_admin_data.py re-checks them). Binary types need option 6 (BinAdminDataAllowed); the library does not
# enforce that, the CAP and the hub plug-ins do. "wire" = proven on a live hub by this application; "source" = read from the CAP/hub code.
_GUIDE = {
    "E1": {"dir": "legacy hub header", "bin": False},
    "E0": {"dir": "subscriber orders and responses (CAP, Prm, PacFix)", "bin": False, "cap_in": True},
    "M0": {"dir": "MAP member orders and responses", "bin": False, "cap_in": True},
    "A1": {"dir": "hub application header", "bin": False},
    "A2": {"dir": "reply-on header", "bin": False},
    "G0": {"dir": "wrapper around another block", "bin": False},
    "B1": {"dir": "deprecated", "bin": True},
    "B2": {"dir": "hub latency header", "bin": True},
    "B3": {"dir": "orders INTO the hub (CAP to hub)", "bin": True},
    "B4": {"dir": "responses FROM the hub", "bin": True, "out_only": True},
    "B5": {"dir": "time differences", "bin": True, "out_only": True},
    "RR": {"dir": "Rdf relay", "bin": True},
}
_DOMAINS = {"I": "intermediate", "P": "public", "M": "member", "S": "subscriber", "X": "internal", "R": "rejected", "L": "lost", "A": "start of extent", "Z": "end of extent"}

DEFAULT_LAYOUTS: Dict[str, Dict[str, Any]] = {}
for _k, _d in _DEFS.items():
    DEFAULT_LAYOUTS[_k] = {**_d, "verified": bool(_d.get("verified")), "documented": True,
                           "evidence": "wire" if _d.get("verified") else "source", "guide": _GUIDE.get(_k, {})}


def _time_ok(v: str) -> bool:
    """MMDDHHMMSScc: 12 digits with a real month / day / hour / minute / second (blank is fine: not filled yet)."""
    if not v.strip():
        return True
    if len(v) != 12 or not v.isdigit():
        return False
    mo, dd, hh, mi, ss = int(v[0:2]), int(v[2:4]), int(v[4:6]), int(v[6:8]), int(v[8:10])
    return 1 <= mo <= 12 and 1 <= dd <= 31 and hh <= 23 and mi <= 59 and ss <= 60


def wire_checks(admin: bytes, lay: Optional[dict]) -> List[dict]:
    """Rules from the MMTP Expert Guide applied to one admin block: [{"ok": True|False|None, "text": ...}] (None = information)."""
    out: List[dict] = []
    n = len(admin)
    typ = admin[:2].decode("ascii", errors="replace")
    out.append({"ok": n <= ADMIN_MAX, "text": f"{n} bytes; admin data is at most {ADMIN_MAX} bytes (the hub limit HUB_MAX_ETT_LEN)"})
    if not lay:
        out.append({"ok": False, "text": f'Unknown type "{typ}": the hub answers ERR-IND InvalidField sub 6 (invalid admin data)'})
        return out
    g = lay.get("guide") or {}
    out.append({"ok": n == lay["size"], "text": f"{typ} must be exactly {lay['size']} bytes (ERR-IND InvalidField sub 6 otherwise); this block has {n}"})
    if g.get("cap_in"):
        out.append({"ok": n >= 50, "text": "Through a CAP only E0 or M0 of at least 50 bytes are accepted from the subscriber side"})
    else:
        out.append({"ok": None, "text": "A CAP accepts only E0 or M0 from the subscriber side; this type is for a hub-side session"})
    if g.get("bin"):
        out.append({"ok": None, "text": "Binary type: usable only when option 6 (BinAdminDataAllowed) was negotiated and the hub allows it"})
    if g.get("out_only"):
        out.append({"ok": None, "text": f"{typ} is what the hub sends back; a client does not normally send it"})
    for f in lay["fields"]:
        if f["name"] in ("SendTime", "ReceiptTime", "ReceiveTime") and f.get("enc", "a") == "a":
            v = admin[f["offset"]: f["offset"] + f["length"]].decode("ascii", errors="replace")
            if len(v) == f["length"] and not _time_ok(v):
                out.append({"ok": False, "text": f"{f['name']} \"{v}\" is not a valid MMDDHHMMSScc time"})
        if f["name"] == "Domain" and f["offset"] + 1 <= n:
            c = admin[f["offset"]: f["offset"] + 1].decode("ascii", errors="replace")
            if c.strip() and c not in _DOMAINS:
                out.append({"ok": False, "text": f"Domain \"{c}\" is not one of {', '.join(_DOMAINS)}"})
    return out
TYPES = ["AUTO", "M0", "E0", "E1", "A1", "A2", "G0", "B1", "B2", "B3", "B4", "B5", "RR", "RAW"]

# ---- what can get a live session dropped (MMTP Expert Guide 8.13 / 9, hub plug-in HeaderType filter) --------------------------------
# A CAP accepts DATA from the subscriber side only with E0 or M0 (>= 50 bytes); anything else is ERR-IND and the CAP logs the session
# out. A hub plug-in with a HeaderType filter answers an unauthorised type with DCNX reason 8. Binary types also need option #6, which
# this application does not request at login. So one click on the wrong type can disconnect the user's session: the API asks for an
# explicit confirmation (confirm_risky) before sending anything but Automatic / M0 / E0.
SAFE_TYPES = {"AUTO", "M0", "E0"}
_BIN = {"B1", "B2", "B3", "B4", "B5", "RR"}

# where the order path finds the broker (mmtp_service/dynamic_sender.extract_broker_from_app_data, proven on the wire)
_BROKER_AT = {"0001": (103, 106), "0002": (103, 106), "0003": (34, 37)}


def broker_from_app(app: str) -> str:
    """The member / broker of an SLE order (0001 / 0002 / 0003) at the same place the Orders tab takes it from; '' when there is none.
    The Advanced tab promised "blank = from the order" for OnMember, but the raw send left it blank (an ACL on M0.OnMember refuses that)."""
    if len(app) < 20:
        return ""
    at = _BROKER_AT.get(app[16:20])
    if not at or len(app) < at[1]:
        return ""
    return app[at[0]:at[1]].strip()


def risks(spec: Optional[dict], layouts: Optional[dict] = None) -> List[str]:
    """Why sending with this admin spec may get the session refused or dropped ([] = the types this application uses every day)."""
    spec = spec or {}
    typ = str(spec.get("type") or "AUTO").upper()
    if typ == "RAW":
        raw = str(spec.get("raw") or "")
        typ = raw[:2].upper() if len(raw) >= 2 else "??"
        lay = (layouts or DEFAULT_LAYOUTS).get(typ)
        out = []
        if typ not in ("M0", "E0"):
            out.append(f'raw block of type "{typ}": a CAP accepts only E0 or M0 from the subscriber side (the session is logged out otherwise)')
        if lay and "{" not in raw and len(raw) != lay["size"]:
            out.append(f"raw {typ} block of {len(raw)} bytes; the type is exactly {lay['size']} bytes (ERR-IND InvalidField 6 drops the session)")
        return out
    if typ in SAFE_TYPES:
        return []
    out = [f"{typ}: a CAP accepts only E0 or M0 from the subscriber side, and a hub plug-in with a HeaderType filter disconnects (reason 8)"]
    if typ in _BIN:
        out.append(f"{typ} is binary: the hub accepts it only when option #6 (binary admin data) was negotiated, and this application does not request it at login")
    if typ in ("B4", "B5"):
        out.append(f"{typ} is what the hub sends back; a client does not send it")
    if typ == "B1":
        out.append("B1 is deprecated since 2007 (replaced by B2)")
    return out

_TOKEN = re.compile(r"\{(MSGID|SENDTIME)\}")


class AdminDataError(ValueError):
    pass


def merge_layouts(override_json: Optional[str]) -> Dict[str, Dict[str, Any]]:
    """Built-in layouts + the optional JSON from System Configuration (MMTP_ADMIN_LAYOUTS). A bad override is ignored, never fatal."""
    out = copy.deepcopy(DEFAULT_LAYOUTS)
    if not override_json or not override_json.strip():
        return out
    try:
        extra = json.loads(override_json)
        for name, lay in (extra or {}).items():
            if not isinstance(lay, dict) or not isinstance(lay.get("fields"), list):
                continue
            fields = []
            for f in lay["fields"]:
                off, ln = int(f["offset"]), int(f["length"])
                if off < 0 or ln < 1 or off + ln > ADMIN_MAX:
                    raise ValueError("field outside the admin block")
                enc = str(f.get("enc", "a"))
                if enc not in ("a", "nested", *_INT):
                    raise ValueError("unknown encoding")
                fields.append({"name": str(f["name"])[:24], "offset": off, "length": ln, "enc": enc, "auto": str(f.get("auto", "")),
                               "help": str(f.get("help", ""))[:200], "assumed": False})
            out[str(name)[:2].upper()] = {"title": str(lay.get("title", name))[:120], "size": max(1, min(ADMIN_MAX, int(lay.get("size", 128)))),
                                          "verified": False, "documented": False, "family": "ascii", "status": "custom", "role": "Custom layout from System Configuration", "fields": fields}
    except Exception:
        return copy.deepcopy(DEFAULT_LAYOUTS)
    return out


def send_time(now: Optional[datetime] = None) -> str:
    now = now or datetime.now()
    return f"{now.month:02d}{now.day:02d}{now.hour:02d}{now.minute:02d}{now.second:02d}{now.microsecond // 10000:02d}"


def _ascii(s: str) -> str:
    return s.encode("ascii", errors="replace").decode("ascii")


def _pack_int(enc: str, text: str, name: str) -> bytes:
    fmt, ln = _INT[enc]
    t = (text or "").strip()
    try:
        v = int(t) if t else 0
        return struct.pack(fmt, v)
    except (ValueError, struct.error):
        raise AdminDataError(f"{name}: {t!r} is not a valid {ln * 8}-bit {'unsigned ' if enc[0] == 'u' else ''}whole number")


def build(spec: Optional[dict], msg_id_counter: int, layouts: Optional[dict] = None, now: Optional[datetime] = None,
          on_member: str = "", markers: bool = False, _depth: int = 0) -> bytes:
    """Admin bytes for ONE message.

    spec = {"type": "M0"|"E0"|...|"RAW"|"AUTO", "fields": {"RouteData": "..."}, "nested": {"type": "M0", "fields": {...}},
            "patches": [{"offset": 40, "text": "xx"}], "raw": "E0{MSGID}{SENDTIME}..."}
    AUTO (or no spec) = the classic M0 block with ``on_member`` (the broker) filled in.  A known type always has its exact size.
    """
    layouts = layouts or DEFAULT_LAYOUTS
    spec = spec or {}
    # input bounds: this is user-supplied JSON that reaches a socket
    if len(spec.get("patches") or []) > 64 or len(spec.get("fields") or {}) > 64 or len(str(spec.get("raw") or "")) > 2000:
        raise AdminDataError("admin data spec is too large")
    typ = str(spec.get("type") or "AUTO").upper()
    if typ == "AUTO":
        typ = "M0"
    stamp, mid = send_time(now), f"{int(msg_id_counter):06d}".ljust(MSGID_LEN)
    if markers:     # hubd fills these two runs per message (see tools/hubd/api.go buildRaw): ONE message-id counter per session
        stamp, mid = "\x02" * SENDTIME_LEN, "\x01" * MSGID_LEN
    if typ == "RAW":
        raw = str(spec.get("raw") or "")
        if not raw:
            raise AdminDataError("raw admin data is empty")
        raw = _TOKEN.sub(lambda m: mid if m.group(1) == "MSGID" else stamp, raw)
        raw = raw if markers else _ascii(raw)
        if len(raw) > ADMIN_MAX:
            raise AdminDataError(f"admin data is {len(raw)} bytes; the protocol limit is {ADMIN_MAX}")
        return raw.encode("ascii")
    lay = layouts.get(typ)
    if lay is None:
        raise AdminDataError(f"unknown admin data type {typ!r}")
    size = int(lay.get("size") or 128)
    if not 1 <= size <= ADMIN_MAX:
        raise AdminDataError(f"admin size must be 1..{ADMIN_MAX}")
    buf = bytearray(b" " * size)
    given = {str(k): str(v) for k, v in (spec.get("fields") or {}).items()}
    if typ in ("M0", "A2", "G0") and on_member and "OnMember" not in given:
        given["OnMember"] = on_member
    if typ in ("B2", "B3", "B4") and on_member and "MemberId" not in given:
        given["MemberId"] = on_member
    for f in lay["fields"]:
        auto, enc = f.get("auto", ""), f.get("enc", "a")
        end = f["offset"] + f["length"]
        if end > size:
            raise AdminDataError(f"field {f['name']} does not fit in {size} bytes")
        if enc == "nested":
            if _depth:
                raise AdminDataError("a G0 inside a G0 is rejected by the hub")
            ns = dict(spec.get("nested") or {"type": "M0"})
            if str(ns.get("type", "")).upper() in ("G0", "RAW", "AUTO") and str(ns.get("type", "")).upper() != "AUTO":
                raise AdminDataError("the embedded header must be one of the normal types (not G0 or Raw)")
            inner = build(ns, msg_id_counter, layouts, now, on_member, markers, _depth + 1)
            buf[f["offset"]: end] = inner[: f["length"]].ljust(f["length"], b"\x00")
            continue
        if enc in _INT:
            val = given.get(f["name"], "")
            if auto == "now_us" and not val.strip():
                val = str(int(time.time() * 1_000_000))
            buf[f["offset"]: end] = _pack_int(enc, val, f["name"])
            continue
        if auto == "type":
            val = typ
        elif auto == "msgid":
            val = mid
        elif auto == "sendtime":
            val = stamp
        else:
            val = given.get(f["name"], "")
        if f["name"] in given and not auto:
            val = given[f["name"]]
        buf[f["offset"]: end] = _ascii(val)[: f["length"]].ljust(f["length"]).encode("ascii")
    for p in spec.get("patches") or []:
        off, txt = int(p.get("offset", -1)), _ascii(str(p.get("text", "")))
        if off < 0 or off + len(txt) > size:
            raise AdminDataError(f"patch at {off} does not fit in {size} bytes")
        buf[off: off + len(txt)] = txt.encode("ascii")
    return bytes(buf)


def _show(raw: bytes, enc: str) -> str:
    if enc in _INT:
        fmt, ln = _INT[enc]
        return str(struct.unpack(fmt, raw[:ln].ljust(ln, b"\x00"))[0]) if len(raw) >= ln else ""
    if enc == "nested":
        return raw[:2].decode("ascii", errors="replace") + ("…" if raw.strip(b"\x00") else "")
    return raw.decode("ascii", errors="replace").rstrip(" \x00")


def describe(admin: bytes, layouts: Optional[dict] = None, _depth: int = 0) -> dict:
    """Break received / built admin bytes into named fields (by the layout of its 2-character type), binary fields decoded."""
    layouts = layouts or DEFAULT_LAYOUTS
    typ = admin[:2].decode("ascii", errors="replace")
    lay = layouts.get(typ)
    fields: List[dict] = []
    nested = None
    if lay:
        for f in lay["fields"]:
            enc, seg = f.get("enc", "a"), admin[f["offset"]: f["offset"] + f["length"]]
            fields.append({"name": f["name"], "offset": f["offset"], "length": f["length"], "enc": enc, "help": f.get("help", ""),
                           "value": _show(seg, enc), "assumed": bool(f.get("assumed")), "present": len(seg) == f["length"]})
        if lay.get("family") == "nested" and not _depth and len(admin) >= 255:
            nested = describe(admin[127:255].rstrip(b"\x00"), layouts, 1)
    text = "".join(chr(b) if 32 <= b < 127 else "." for b in admin)
    out = {"type": typ, "known": lay is not None, "verified": bool(lay and lay.get("verified")), "length": len(admin), "fields": fields, "text": text,
           "expected_size": lay["size"] if lay else None, "size_ok": (len(admin) == lay["size"]) if lay else None,
           "title": lay["title"] if lay else "", "family": lay.get("family") if lay else None, "role": lay.get("role", "") if lay else "",
           "evidence": lay.get("evidence", "") if lay else "", "checks": wire_checks(admin, lay)}
    if nested:
        out["nested"] = nested
    return out
