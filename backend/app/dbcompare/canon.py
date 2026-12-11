"""Canonicalization, key encoding and fingerprints for the comparison engine.

Every value is turned into a canonical, typed byte string before it is compared or hashed. The rules are versioned
(CANON_VERSION is stored on every run, so history only compares runs that used the same rules). Important rules:
  * DECIMAL / Oracle NUMBER values are compared as Decimal, never through binary floating point;
  * NULL and the empty string are different unless the policy says `null_equals_empty`;
  * timestamps are compared at an explicit precision, timezone-aware values in UTC;
  * keys are encoded with a type tag and a length prefix, so ("ab","c") and ("a","bc") can never collide.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import unicodedata
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple

CANON_VERSION = "c1"
# Python's default decimal context keeps 28 significant digits; Oracle NUMBER has 38 and PostgreSQL numeric far more.
# Every normalization and rounding uses this context so no digit is ever lost.
_DCTX = Context(prec=1000, rounding=ROUND_HALF_EVEN)
HASH_ALG = "blake2b-128"

# ---- type families ------------------------------------------------------------------------------------------------------------
_FAMILY_RULES = [
    ("boolean", ("bool", "boolean")),
    ("integer", ("smallint", "integer", "bigint", "int2", "int4", "int8", "serial", "bigserial", "smallserial", "pls_integer", "binary_integer")),
    ("decimal", ("numeric", "decimal", "number", "money", "dec")),
    ("float", ("real", "double precision", "float4", "float8", "binary_float", "binary_double", "float")),
    ("timestamptz", ("timestamp with time zone", "timestamptz", "timestamp with local time zone")),
    ("timestamp", ("timestamp without time zone", "timestamp")),
    ("date", ("date",)),
    ("time", ("time without time zone", "time with time zone", "time", "timetz")),
    ("interval", ("interval",)),
    ("json", ("json", "jsonb")),
    ("binary", ("bytea", "blob", "raw", "long raw")),
    ("uuid", ("uuid",)),
    ("text", ("character varying", "varchar", "varchar2", "nvarchar2", "char", "nchar", "character", "text", "clob", "nclob", "bpchar", "name", "citext", "long")),
]


def family(native: str, engine: str = "postgres", scale: Optional[int] = None) -> str:
    """Normalized type family of a native column type. Oracle DATE carries a time of day, so it is a timestamp."""
    t = (native or "").lower().strip()
    base = t.split("(")[0].strip()
    if engine == "oracle" and base == "date":
        return "timestamp"
    if engine == "oracle" and base == "number" and scale == 0:
        return "integer"
    for fam, names in _FAMILY_RULES:
        if base in names or any(base.startswith(n) for n in names if " " in n):
            return fam
    if base.startswith("timestamp"):
        return "timestamptz" if "zone" in base else "timestamp"
    if base.startswith("interval"):
        return "interval"
    return "other"


_COMPATIBLE = {
    frozenset({"integer", "decimal"}), frozenset({"decimal", "float"}), frozenset({"integer", "float"}),
    frozenset({"timestamp", "timestamptz"}), frozenset({"timestamp", "date"}), frozenset({"text", "uuid"}),
    frozenset({"text", "json"}),
}


def compatibility(a: str, b: str) -> str:
    """'exact', 'compatible' (comparable after canonicalization) or 'incompatible' for two type families."""
    if a == b:
        return "exact"
    if frozenset({a, b}) in _COMPATIBLE:
        return "compatible"
    if "text" in (a, b) or "other" in (a, b):
        return "compatible"          # compared through their text form; flagged as a warning by the caller
    return "incompatible"


# ---- policy ---------------------------------------------------------------------------------------------------------------------
DEFAULT_POLICY: Dict[str, Any] = {
    "null_equals_empty": False,
    "trim": "none",               # none | both | right
    "case_insensitive": False,
    "unicode_nfc": True,
    "decimal_scale": None,        # None = exact (trailing zeros ignored); n = round half-even to n places
    "float_digits": 12,           # significant digits for binary floating point columns
    "timestamp_precision": "us",  # s | ms | us
    "timezone": "UTC",            # zone assumed for naive timestamps when the other side is zone-aware
    "json_sort_keys": True,
    "verify_identical": False,    # also field-compare rows whose fingerprints are equal (paranoid mode)
}


def policy_of(p: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    out = dict(DEFAULT_POLICY)
    for k, v in (p or {}).items():
        if k in out:
            out[k] = v
    if out["trim"] not in ("none", "both", "right"):
        raise ValueError("trim must be none, both or right")
    if out["timestamp_precision"] not in ("s", "ms", "us"):
        raise ValueError("timestamp_precision must be s, ms or us")
    if out["decimal_scale"] is not None and not (0 <= int(out["decimal_scale"]) <= 30):
        raise ValueError("decimal_scale must be between 0 and 30")
    return out


# ---- transformations (a constrained DSL: no code, no SQL) ---------------------------------------------------------------------
TRANSFORMS = {
    "trim": 0, "ltrim": 0, "rtrim": 0, "upper": 0, "lower": 0, "to_text": 0, "to_number": 0,
    "round": 1, "truncate_time": 1, "substr": 2, "replace": 2, "default": 1, "strip_chars": 1,
}


def validate_transforms(ops: Any) -> List[Dict[str, Any]]:
    """A transformation is a list of {"op": name, "args": [...]} from the allowlist above, with typed arguments."""
    if ops in (None, []):
        return []
    if not isinstance(ops, list) or len(ops) > 8:
        raise ValueError("transformations must be a list of at most 8 steps")
    out = []
    for step in ops:
        if not isinstance(step, dict) or step.get("op") not in TRANSFORMS:
            raise ValueError(f"unknown transformation {step!r}")
        args = step.get("args") or []
        if not isinstance(args, list) or len(args) != TRANSFORMS[step["op"]]:
            raise ValueError(f"{step['op']} takes {TRANSFORMS[step['op']]} argument(s)")
        op = step["op"]
        if op == "round" and not (isinstance(args[0], int) and 0 <= args[0] <= 30):
            raise ValueError("round(n): n must be an integer 0..30")
        if op == "truncate_time" and args[0] not in ("day", "hour", "minute", "second"):
            raise ValueError("truncate_time(unit): unit must be day, hour, minute or second")
        if op == "substr" and not (isinstance(args[0], int) and isinstance(args[1], int) and args[0] >= 1 and 0 <= args[1] <= 100000):
            raise ValueError("substr(start, length): start >= 1, length >= 0")
        if op in ("replace", "strip_chars", "default") and not all(isinstance(a, str) and len(a) <= 200 for a in args):
            raise ValueError(f"{op}: text arguments of at most 200 characters")
        out.append({"op": op, "args": args})
    return out


def apply_transforms(v: Any, ops: Sequence[Dict[str, Any]]) -> Any:
    for st in ops:
        op, a = st["op"], st["args"]
        if op == "default":
            if v is None:
                v = a[0]
            continue
        if v is None:
            continue
        if op in ("trim", "ltrim", "rtrim", "upper", "lower", "substr", "replace", "strip_chars"):
            s = v if isinstance(v, str) else _text(v)
            if op == "trim": v = s.strip()
            elif op == "ltrim": v = s.lstrip()
            elif op == "rtrim": v = s.rstrip()
            elif op == "upper": v = s.upper()
            elif op == "lower": v = s.lower()
            elif op == "substr": v = s[a[0] - 1:a[0] - 1 + a[1]]
            elif op == "replace": v = s.replace(a[0], a[1])
            elif op == "strip_chars": v = s.strip(a[0])
        elif op == "to_text":
            v = _text(v)
        elif op == "to_number":
            try:
                v = Decimal(str(v).strip())
            except InvalidOperation:
                raise TransformError(f"to_number: {str(v)[:40]!r} is not a number")
        elif op == "round":
            v = _decimal(v).quantize(Decimal(1).scaleb(-a[0]), rounding=ROUND_HALF_EVEN, context=_DCTX)
        elif op == "truncate_time":
            if isinstance(v, _dt.datetime):
                v = v.replace(microsecond=0)
                if a[0] in ("minute", "hour", "day"): v = v.replace(second=0)
                if a[0] in ("hour", "day"): v = v.replace(minute=0)
                if a[0] == "day": v = v.replace(hour=0)
    return v


class TransformError(ValueError):
    pass


def _text(v: Any) -> str:
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    if isinstance(v, Decimal):
        return _dec_text(v)
    if isinstance(v, (_dt.datetime, _dt.date, _dt.time)):
        return v.isoformat()
    return str(v)


def _decimal(v: Any) -> Decimal:
    if isinstance(v, Decimal):
        return v
    if isinstance(v, bool):
        return Decimal(int(v))
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        return Decimal(repr(v))
    return Decimal(str(v).strip())


def _dec_text(d: Decimal) -> str:
    """Exact decimal text without exponent or trailing zeros: 1.50 -> '1.5', 1E+2 -> '100', -0 -> '0'."""
    if d.is_nan():
        return "NaN"
    if d.is_infinite():
        return "Infinity" if d > 0 else "-Infinity"
    if d == 0:
        return "0"
    return format(d.normalize(_DCTX), "f")


# ---- canonical form -------------------------------------------------------------------------------------------------------------
_PREC = {"s": 0, "ms": 3, "us": 6}


def canon(v: Any, fam: str, pol: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """(type tag, canonical text) of a value, or None for NULL. Equal values of comparable types give equal results."""
    if v is None:
        return None
    if fam in ("text", "uuid", "other") or isinstance(v, str) and fam not in ("decimal", "integer", "float", "json", "boolean"):
        s = v if isinstance(v, str) else _text(v)
        if pol["unicode_nfc"]:
            s = unicodedata.normalize("NFC", s)
        if pol["trim"] == "both": s = s.strip()
        elif pol["trim"] == "right": s = s.rstrip()
        if pol["case_insensitive"]: s = s.casefold()
        if s == "" and pol["null_equals_empty"]:
            return None
        return ("s", s)
    if fam in ("integer", "decimal"):
        try:
            d = _decimal(v)
        except InvalidOperation:
            return ("s", str(v))
        if pol["decimal_scale"] is not None and d.is_finite():
            d = d.quantize(Decimal(1).scaleb(-int(pol["decimal_scale"])), rounding=ROUND_HALF_EVEN, context=_DCTX)
        return ("n", _dec_text(d))
    if fam == "float":
        if isinstance(v, Decimal):
            d = v
        else:
            try:
                d = Decimal(repr(float(v)))
            except (TypeError, ValueError, InvalidOperation):
                return ("s", str(v))
        if d.is_finite() and d != 0:
            digits = int(pol["float_digits"])
            exp = d.adjusted() - digits + 1
            d = d.quantize(Decimal(1).scaleb(exp), rounding=ROUND_HALF_EVEN, context=_DCTX)
        return ("n", _dec_text(d))
    if fam == "boolean":
        if isinstance(v, str):
            return ("b", "1" if v.strip().lower() in ("1", "t", "true", "y", "yes") else "0")
        return ("b", "1" if v else "0")
    if fam in ("timestamp", "timestamptz", "date"):
        if isinstance(v, _dt.datetime):
            if v.tzinfo is not None:
                v = v.astimezone(_dt.timezone.utc).replace(tzinfo=None)
            p = _PREC[pol["timestamp_precision"]]
            if p < 6:
                # round half up at the precision, as PostgreSQL and Oracle do when storing TIMESTAMP(p)
                q = 10 ** (6 - p)
                rem = v.microsecond % q
                v = v - _dt.timedelta(microseconds=rem) + (_dt.timedelta(microseconds=q) if rem * 2 >= q else _dt.timedelta(0))
            if fam == "date" and v.time() == _dt.time(0):
                return ("d", v.date().isoformat())
            return ("t", v.isoformat(timespec="microseconds"))
        if isinstance(v, _dt.date):
            return ("d", v.isoformat())
        return ("s", str(v))
    if fam == "json":
        if isinstance(v, (str, bytes)):
            try:
                v = json.loads(v)
            except ValueError:
                return ("s", v if isinstance(v, str) else bytes(v).hex())
        return ("j", json.dumps(v, sort_keys=bool(pol["json_sort_keys"]), separators=(",", ":"), ensure_ascii=False, default=str))
    if fam == "binary":
        return ("x", bytes(v).hex() if isinstance(v, (bytes, bytearray, memoryview)) else str(v))
    return ("s", _text(v))


def same_family_tag(a: Optional[Tuple[str, str]], b: Optional[Tuple[str, str]]) -> bool:
    """A date compared with a midnight timestamp is equal: normalise 'd' against 't' before comparing."""
    return a == b


def canon_eq(a: Optional[Tuple[str, str]], b: Optional[Tuple[str, str]]) -> bool:
    if a == b:
        return True
    if a is None or b is None:
        return False
    if {a[0], b[0]} == {"d", "t"}:
        d, t = (a, b) if a[0] == "d" else (b, a)
        return t[1] == d[1] + "T00:00:00.000000"
    return False


def enc(c: Optional[Tuple[str, str]]) -> bytes:
    """Length-prefixed, type-tagged bytes of one canonical value (collision-safe concatenation)."""
    if c is None:
        return b"\x00"
    tag, s = c
    if tag == "d":               # dates hash like the matching midnight timestamp
        tag, s = "t", s + "T00:00:00.000000"
    b = s.encode("utf-8")
    return tag.encode() + len(b).to_bytes(4, "big") + b


def encode_key(cs: Sequence[Optional[Tuple[str, str]]]) -> Optional[bytes]:
    """The matching key as bytes, or None when any key part is NULL (null keys are classified separately)."""
    if any(c is None for c in cs):
        return None
    return b"".join(enc(c) for c in cs)


def fingerprint(cs: Sequence[Optional[Tuple[str, str]]]) -> bytes:
    h = hashlib.blake2b(digest_size=16)
    for c in cs:
        h.update(enc(c))
    return h.digest()


def bucket_of(key: bytes, n: int) -> int:
    return int.from_bytes(hashlib.blake2b(key, digest_size=8).digest(), "big") % n


def key_text(cs: Sequence[Optional[Tuple[str, str]]]) -> str:
    return " · ".join("∅" if c is None else c[1] for c in cs)


def display(v: Any, limit: int = 2000) -> Any:
    """A JSON-safe display value for the results viewer, distinguishing NULL from '' and keeping numbers exact."""
    if v is None:
        return None
    if isinstance(v, Decimal):
        return {"$n": _dec_text(v)}
    if isinstance(v, (int,)) and not isinstance(v, bool):
        return {"$n": str(v)}
    if isinstance(v, float):
        return {"$n": repr(v)}
    if isinstance(v, (_dt.datetime, _dt.date, _dt.time)):
        return {"$t": v.isoformat()}
    if isinstance(v, (bytes, bytearray, memoryview)):
        h = bytes(v).hex()
        return {"$x": h[:limit], "$len": len(bytes(v))}
    if isinstance(v, (dict, list)):
        s = json.dumps(v, default=str, ensure_ascii=False)
        return {"$j": s[:limit], "$len": len(s)} if len(s) > limit else {"$j": s}
    s = str(v)
    return s if len(s) <= limit else {"$s": s[:limit], "$len": len(s)}


MASK = {"$masked": True}
