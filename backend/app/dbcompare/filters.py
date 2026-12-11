"""Filter AST -> parameterized SQL (PostgreSQL and Oracle), and SQL building for datasets.

A filter is a tree:
    {"type": "group", "op": "and" | "or", "not": false, "children": [ ... ]}
    {"type": "cond", "column": "<dataset column alias>", "cmp": "=", "value": ..., "value2": ..., "values": [...]}
Columns are checked against the dataset's columns, values are typed by the column's family and always sent as bind
parameters. Identifiers are quoted after being checked against the discovered schema, never taken as free text.
"""
from __future__ import annotations

import datetime as _dt
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

CMPS = {"=", "!=", "<", ">", "<=", ">=", "in", "not_in", "between", "is_null", "not_null", "like", "not_like"}
_ORDER_CMPS = {"<", ">", "<=", ">=", "between"}
MAX_NODES = 200
MAX_IN = 1000
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]{0,127}$")


class FilterError(ValueError):
    pass


def quote(ident: str, dialect: str) -> str:
    """A quoted identifier. Names come from the discovered schema; anything else is refused."""
    if not isinstance(ident, str) or not ident or len(ident) > 128 or '"' in ident or "\x00" in ident:
        raise FilterError(f"invalid identifier {ident!r}")
    return f'"{ident}"'


def _typed(v: Any, fam: str) -> Any:
    if v is None:
        raise FilterError("a value is required")
    try:
        if fam in ("integer", "decimal", "float"):
            if isinstance(v, bool):
                raise FilterError("a number is required")
            d = Decimal(str(v).strip())
            if not d.is_finite():
                raise FilterError("a finite number is required")
            return int(d) if fam == "integer" and d == d.to_integral_value() else d
        if fam in ("timestamp", "timestamptz"):
            t = v if isinstance(v, _dt.datetime) else _dt.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
            if fam == "timestamp" and t.tzinfo is not None:
                t = t.astimezone(_dt.timezone.utc).replace(tzinfo=None)
            if fam == "timestamptz" and t.tzinfo is None:
                t = t.replace(tzinfo=_dt.timezone.utc)
            return t
        if fam == "date":
            return v if isinstance(v, _dt.date) else _dt.date.fromisoformat(str(v).strip()[:10])
        if fam == "boolean":
            if isinstance(v, bool):
                return v
            s = str(v).strip().lower()
            if s in ("true", "1", "t", "yes"):
                return True
            if s in ("false", "0", "f", "no"):
                return False
            raise FilterError(f"{v!r} is not true/false")
    except (InvalidOperation, ValueError) as e:
        if isinstance(e, FilterError):
            raise
        raise FilterError(f"{str(v)[:40]!r} is not a valid {fam} value")
    s = str(v)
    if len(s) > 4000:
        raise FilterError("text values are limited to 4000 characters")
    return s


def validate(node: Any, columns: Dict[str, str], _count: Optional[List[int]] = None) -> Optional[Dict[str, Any]]:
    """Checked copy of a filter tree. `columns` maps dataset column alias -> type family."""
    if node in (None, {}):
        return None
    count = _count if _count is not None else [0]
    count[0] += 1
    if count[0] > MAX_NODES:
        raise FilterError(f"filters are limited to {MAX_NODES} conditions and groups")
    if not isinstance(node, dict):
        raise FilterError("invalid filter")
    if node.get("type") == "group":
        op = node.get("op", "and")
        if op not in ("and", "or"):
            raise FilterError("a group joins its conditions with AND or OR")
        kids = [validate(k, columns, count) for k in (node.get("children") or [])]
        kids = [k for k in kids if k]
        if not kids:
            return None
        return {"type": "group", "op": op, "not": bool(node.get("not")), "children": kids}
    if node.get("type") != "cond":
        raise FilterError("invalid filter node")
    col, cmp = node.get("column"), node.get("cmp")
    if col not in columns:
        raise FilterError(f"unknown column {col!r} in the filter")
    if cmp not in CMPS:
        raise FilterError(f"unknown comparison {cmp!r}")
    fam = columns[col]
    out: Dict[str, Any] = {"type": "cond", "column": col, "cmp": cmp}
    if cmp in ("like", "not_like") and fam not in ("text", "uuid", "other"):
        raise FilterError(f"LIKE works on text columns; {col} is {fam}")
    if cmp in _ORDER_CMPS and fam in ("boolean", "json", "binary"):
        raise FilterError(f"{col} ({fam}) cannot be ordered")
    if cmp in ("in", "not_in"):
        vals = node.get("values")
        if not isinstance(vals, list) or not vals:
            raise FilterError("IN needs at least one value")
        if len(vals) > MAX_IN:
            raise FilterError(f"IN is limited to {MAX_IN} values")
        out["values"] = [_typed(v, fam) for v in vals]
    elif cmp == "between":
        a, b = _typed(node.get("value"), fam), _typed(node.get("value2"), fam)
        try:
            if a > b:
                raise FilterError("BETWEEN: the first value must not be greater than the second")
        except TypeError:
            pass
        out["value"], out["value2"] = a, b
    elif cmp not in ("is_null", "not_null"):
        out["value"] = _typed(node.get("value"), fam)
    return out


class Params:
    """Bind parameter collector: $1, $2 ... for PostgreSQL, :p1, :p2 ... for Oracle."""

    def __init__(self, dialect: str, start: int = 0):
        self.dialect, self.values = dialect, []
        self.start = start

    def add(self, v: Any) -> str:
        self.values.append(v)
        n = self.start + len(self.values)
        return f"${n}" if self.dialect == "postgres" else f":p{n}"


_SQL_CMP = {"=": "=", "!=": "<>", "<": "<", ">": ">", "<=": "<=", ">=": ">="}


def compile_filter(node: Optional[Dict[str, Any]], exprs: Dict[str, str], params: Params) -> str:
    """SQL text for a validated tree. `exprs` maps dataset column alias -> the SQL expression it reads (already quoted)."""
    if not node:
        return ""
    if node["type"] == "group":
        parts = [compile_filter(k, exprs, params) for k in node["children"]]
        joined = f" {node['op'].upper()} ".join(f"({p})" for p in parts if p)
        return f"NOT ({joined})" if node.get("not") else joined
    e, cmp = exprs[node["column"]], node["cmp"]
    if cmp == "is_null":
        return f"{e} IS NULL"
    if cmp == "not_null":
        return f"{e} IS NOT NULL"
    if cmp in ("in", "not_in"):
        ph = ", ".join(params.add(v) for v in node["values"])
        return f"{e} {'NOT IN' if cmp == 'not_in' else 'IN'} ({ph})"
    if cmp == "between":
        return f"{e} BETWEEN {params.add(node['value'])} AND {params.add(node['value2'])}"
    if cmp in ("like", "not_like"):
        esc = " ESCAPE '\\'"
        return f"{e} {'NOT LIKE' if cmp == 'not_like' else 'LIKE'} {params.add(node['value'])}{esc}"
    return f"{e} {_SQL_CMP[cmp]} {params.add(node['value'])}"


def describe(node: Optional[Dict[str, Any]], names: Optional[Dict[str, str]] = None) -> str:
    """Human-readable form of a filter (reports, preflight); `names` turns column ids into column names."""
    if not node:
        return "(no filter: every row)"
    if node["type"] == "group":
        s = f" {node['op'].upper()} ".join(f"({describe(k, names)})" if k["type"] == "group" else describe(k, names) for k in node["children"])
        return f"NOT ({s})" if node.get("not") else s
    c, cmp = (names or {}).get(node["column"], node["column"]), node["cmp"]
    if cmp == "is_null": return f"{c} IS NULL"
    if cmp == "not_null": return f"{c} IS NOT NULL"
    if cmp in ("in", "not_in"): return f"{c} {'NOT IN' if cmp == 'not_in' else 'IN'} ({', '.join(map(str, node['values'][:10]))}{', …' if len(node['values']) > 10 else ''})"
    if cmp == "between": return f"{c} BETWEEN {node['value']} AND {node['value2']}"
    return f"{c} {cmp.replace('_', ' ').upper() if cmp.endswith('like') else cmp} {node['value']!s}"


# ---- dataset SELECT ----------------------------------------------------------------------------------------------------------
JOIN_TYPES = {"inner": "INNER JOIN", "left": "LEFT JOIN", "right": "RIGHT JOIN", "full": "FULL OUTER JOIN"}


def dataset_from(side: Dict[str, Any], dialect: str) -> Tuple[str, Dict[str, Tuple[str, str]]]:
    """FROM clause of one side of a dataset and the qualified column references it offers: (alias, column) -> SQL.

    side = {"tables": [{"alias": "o", "schema": "S", "table": "ORDERS"}, ...],
            "joins": [{"type": "inner", "left": "o", "right": "d", "on": [["o", "ID", "d", "ORDER_ID"], ...]}]}
    A single table is a side with one table and no joins.
    """
    tables = side.get("tables") or []
    if not 1 <= len(tables) <= 8:
        raise FilterError("a dataset side reads 1 to 8 tables")
    by_alias = {}
    for t in tables:
        a = t.get("alias") or "t0"
        if not _IDENT.match(a) or a in by_alias:
            raise FilterError(f"invalid or repeated table alias {a!r}")
        by_alias[a] = t
    first = tables[0]
    sql = f"{quote(first['schema'], dialect)}.{quote(first['table'], dialect)} {quote(first.get('alias') or 't0', dialect)}"
    joined = {first.get("alias") or "t0"}
    for j in side.get("joins") or []:
        r = j.get("right")
        if r not in by_alias or r in joined:
            raise FilterError(f"join to unknown or already joined table {r!r}")
        if j.get("type", "inner") not in JOIN_TYPES:
            raise FilterError("join type must be inner, left, right or full")
        conds = j.get("on") or []
        if not conds:
            raise FilterError("a join needs at least one ON condition")
        on = []
        for c in conds:
            if not (isinstance(c, list) and len(c) == 4) or c[0] not in by_alias or c[2] not in by_alias:
                raise FilterError("ON conditions are [alias, column, alias, column]")
            on.append(f"{quote(c[0], dialect)}.{quote(c[1], dialect)} = {quote(c[2], dialect)}.{quote(c[3], dialect)}")
        t = by_alias[r]
        sql += f" {JOIN_TYPES[j.get('type', 'inner')]} {quote(t['schema'], dialect)}.{quote(t['table'], dialect)} {quote(r, dialect)} ON {' AND '.join(on)}"
        joined.add(r)
    if joined != set(by_alias):
        raise FilterError("every table of a logical dataset must be joined")
    return sql, by_alias


def col_ref(alias: str, column: str, dialect: str) -> str:
    return f"{quote(alias, dialect)}.{quote(column, dialect)}"
