"""Visual Oracle Query Builder: the one engine behind every place in the app that reads values from Oracle without typed SQL.

The browser never sends SQL. It sends a structured definition:

    {"tables": [{"name": "NSC_TCCPOSITIONS", "alias": "P"}],
     "select": [{"table": "P", "column": "CISIN"}, ...],
     "joins":  [{"left": "P", "right": "I", "type": "INNER", "relation": "FK_NAME"}],      # optional
     "filters": {"op": "AND", "items": [{"table": "P", "column": "OWNERSHIPPOS", "operator": ">", "value": 0},
                                         {"op": "OR", "items": [...]}]},                    # nested groups
     "order_by": [{"table": "P", "column": "CISIN", "dir": "ASC"}],
     "limit": 1000, "offset": 0}

and this module checks every identifier against the Oracle data dictionary (and the calling module's profile), every operator against
the column's data type, turns every value into a bind variable, and writes ONE read-only SELECT with a row cap. Nothing typed by a user
is ever concatenated into SQL: identifiers come from the dictionary, values are binds, operators come from a fixed table.

Pure functions (``build_select``, ``build_filter``, ``operators_for``) have no I/O and are unit-tested; the async helpers at the bottom
read metadata through oracle_refdata._execute_query and cache it.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)


class QbError(ValueError):
    """A definition the engine refuses; the message is safe to show to the user."""


# ---- data types and operators -------------------------------------------------------------------------------------------------------
NUMERIC = ("NUMBER", "FLOAT", "BINARY_FLOAT", "BINARY_DOUBLE", "INTEGER", "DECIMAL")
TEXT = ("VARCHAR2", "NVARCHAR2", "CHAR", "NCHAR", "VARCHAR", "CLOB", "NCLOB", "LONG")
DATES = ("DATE", "TIMESTAMP")


def kind_of(data_type: str) -> str:
    t = (data_type or "").upper()
    if t.startswith(DATES):
        return "datetime" if t.startswith("TIMESTAMP") else "date"
    if t.startswith(NUMERIC):
        return "number"
    if t.startswith(TEXT):
        return "text"
    return "other"


CMP = ["=", "!=", ">", ">=", "<", "<="]
TEXT_OPS = ["LIKE", "NOT LIKE", "CONTAINS", "STARTS WITH", "ENDS WITH"]
LIST_OPS = ["IN", "NOT IN"]
RANGE_OPS = ["BETWEEN", "NOT BETWEEN"]
NULL_OPS = ["IS NULL", "IS NOT NULL"]
ALL_OPS = set(CMP + ["<>"] + TEXT_OPS + LIST_OPS + RANGE_OPS + NULL_OPS)


def operators_for(kind: str) -> List[str]:
    """Which operators make sense for a column kind (the browser offers exactly these)."""
    if kind == "number":
        return CMP + LIST_OPS + RANGE_OPS + NULL_OPS
    if kind in ("date", "datetime"):
        return CMP + RANGE_OPS + NULL_OPS
    if kind == "text":
        return ["=", "!="] + TEXT_OPS + LIST_OPS + [">", ">=", "<", "<="] + RANGE_OPS + NULL_OPS
    return ["=", "!="] + NULL_OPS


# ---- limits -------------------------------------------------------------------------------------------------------------------------
MAX_TABLES = 6
MAX_SELECT = 60
MAX_CONDITIONS = 60
MAX_DEPTH = 5
MAX_IN_VALUES = 1000                                 # Oracle's own limit for one IN list
MAX_VALUE_LEN = 400
HARD_ROW_CAP = int(os.getenv("QB_HARD_ROW_CAP", "100000"))
DEFAULT_TIMEOUT_MS = int(os.getenv("QB_TIMEOUT_MS", "30000"))
_IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]{0,127}$")
_ALIAS = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,29}$")


def ident(name: Any, what: str = "name") -> str:
    s = str(name or "").strip().upper()
    if not _IDENT.match(s):
        raise QbError(f"{what} {str(name)[:60]!r} is not a valid Oracle name")
    return s


# ---- metadata the engine validates against --------------------------------------------------------------------------------------
@dataclass
class Column:
    name: str
    data_type: str
    nullable: bool = True
    comment: Optional[str] = None

    @property
    def kind(self) -> str:
        return kind_of(self.data_type)


@dataclass
class Table:
    owner: str
    name: str
    columns: Dict[str, Column] = field(default_factory=dict)
    kind: str = "table"
    comment: Optional[str] = None

    @property
    def full(self) -> str:
        return f"{self.owner}.{self.name}" if self.owner else self.name


@dataclass
class Relation:
    """A join the engine may use: a foreign key from the dictionary or one an administrator approved (QB_RELATIONS)."""
    name: str
    left: str                     # OWNER.TABLE (child)
    left_cols: Tuple[str, ...]
    right: str                    # OWNER.TABLE (parent)
    right_cols: Tuple[str, ...]
    source: str = "foreign key"


@dataclass
class Profile:
    """What one calling module may do. The server holds these; the browser only names one."""
    name: str
    tables: Optional[Tuple[str, ...]] = None            # allowed table names (bare or OWNER.TABLE); None = any visible table
    columns: Optional[Dict[str, Tuple[str, ...]]] = None  # per table: allowed columns; None = all
    multi_table: bool = True
    joins: bool = True
    max_rows: int = 5000
    deny_owners: Tuple[str, ...] = ("SYS", "SYSTEM", "XDB", "MDSYS", "CTXSYS", "ORDSYS", "OUTLN", "DBSNMP", "WMSYS", "LBACSYS",
                                    "APPQOSSYS", "AUDSYS", "GSMADMIN_INTERNAL", "OJVMSYS", "DVSYS", "OLAPSYS")

    def allows_table(self, t: Table) -> bool:
        if t.owner in self.deny_owners:
            return False
        if self.tables is None:
            return True
        return t.name in self.tables or t.full in self.tables

    def allows_column(self, t: Table, col: str) -> bool:
        if self.columns is None:
            return True
        allowed = self.columns.get(t.name) or self.columns.get(t.full)
        return allowed is None or col in allowed


POSITION_COLUMNS = ("CISIN", "NCPTEOMSB", "CIDADC", "SHORTSELLPOS", "OWNERSHIPPOS")
# NSC_TCCPOSITIONS as the positions panel uses it (column types from the live schema): filters on it need no dictionary round trip
POSITIONS_TABLE = Table("", "NSC_TCCPOSITIONS", {n: Column(n, t) for n, t in (("CISIN", "CHAR"), ("NCPTEOMSB", "CHAR"), ("CIDADC", "CHAR"),
                                                                            ("SHORTSELLPOS", "NUMBER"), ("OWNERSHIPPOS", "NUMBER"))})
PROFILES: Dict[str, Profile] = {
    # Design Scenarios / any general lookup: every table the read-only account can see, joins allowed
    "general": Profile("general", max_rows=int(os.getenv("QB_MAX_ROWS", "5000"))),
    # Expected database values in a scenario: one value column, read right after an order
    "scenario": Profile("scenario", max_rows=200),
    # Generate Orders -> Positions & Accounts: only NSC_TCCPOSITIONS and its five columns
    "positions": Profile("positions", tables=("NSC_TCCPOSITIONS",), columns={"NSC_TCCPOSITIONS": POSITION_COLUMNS},
                         multi_table=False, joins=False, max_rows=int(os.getenv("POSITIONS_MAX_LIMIT", "500000"))),
}


def profile(name: Optional[str]) -> Profile:
    p = PROFILES.get((name or "general").strip().lower())
    if p is None:
        raise QbError(f"unknown query profile {name!r}")
    return p


# ---- value handling -------------------------------------------------------------------------------------------------------------
_DATE_FORMATS = ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S",
                 "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y")


def coerce(value: Any, col: Column) -> Any:
    """A user value as the bind it becomes, checked against the column type. Raises QbError with a clear message."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        raise QbError(f"{col.name}: a value is required")
    k = col.kind
    if k == "number":
        if isinstance(value, bool):
            raise QbError(f"{col.name}: expected a number")
        try:
            d = Decimal(str(value).strip().replace(",", ""))
        except (InvalidOperation, ValueError):
            raise QbError(f"{col.name}: {str(value)[:40]!r} is not a number")
        if not d.is_finite():
            raise QbError(f"{col.name}: {str(value)[:40]!r} is not a number")
        return int(d) if d == d.to_integral_value() and abs(d) < 2 ** 63 else d
    if k in ("date", "datetime"):
        if isinstance(value, datetime):
            return value
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day)
        s = str(value).strip().replace("Z", "")
        for f in _DATE_FORMATS:
            try:
                return datetime.strptime(s[:26], f)
            except ValueError:
                continue
        raise QbError(f"{col.name}: {s[:40]!r} is not a date (use YYYY-MM-DD or YYYY-MM-DD HH:MM:SS)")
    s = str(value)
    if len(s) > MAX_VALUE_LEN:
        raise QbError(f"{col.name}: values are at most {MAX_VALUE_LEN} characters")
    return s


_DATE_ONLY = re.compile(r"^\s*(\d{4}-\d{2}-\d{2}|\d{4}/\d{2}/\d{2}|\d{2}/\d{2}/\d{4})\s*$")


def _day_only(value: Any) -> bool:
    """A date given without a time of day ('2026-01-05'): it names the whole day, not its first instant."""
    if isinstance(value, datetime):
        return False
    return isinstance(value, date) or bool(_DATE_ONLY.match(str(value or "")))


def _date_condition(op: str, ref: str, v: Any, v2: Any, col: Column, binds: "_Binds") -> Optional[str]:
    """Comparisons with a whole day on DATE / TIMESTAMP columns (which carry a time of day): '= 2026-01-05' means any time that day,
    '> 2026-01-05' means after that day, BETWEEN two days includes the whole last day. None when no value is a bare day."""
    from datetime import timedelta
    if op in RANGE_OPS:
        if not (_day_only(v) or _day_only(v2)):
            return None
        lo, hi = coerce(v, col), coerce(v2, col)
        hi_end = hi + timedelta(days=1) if _day_only(v2) else None
        a = binds.add(lo)
        if hi_end is not None:
            b = binds.add(hi_end)
            return f"({ref} >= {a} AND {ref} < {b})" if op == "BETWEEN" else f"({ref} < {a} OR {ref} >= {b})"
        b = binds.add(hi)
        return f"({ref} >= {a} AND {ref} <= {b})" if op == "BETWEEN" else f"({ref} < {a} OR {ref} > {b})"
    if op not in CMP or not _day_only(v):
        return None
    start = coerce(v, col)
    end = start + timedelta(days=1)
    if op == "=":
        return f"({ref} >= {binds.add(start)} AND {ref} < {binds.add(end)})"
    if op == "!=":
        return f"({ref} < {binds.add(start)} OR {ref} >= {binds.add(end)})"
    sym, bound = {">": (">=", end), ">=": (">=", start), "<": ("<", start), "<=": ("<", end)}[op]
    return f"{ref} {sym} {binds.add(bound)}"                  # one bind only: Oracle refuses binds the statement does not use


def _like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _dedupe(values: Sequence[Any]) -> List[Any]:
    out, seen = [], set()
    for v in values:
        key = (type(v).__name__, str(v))
        if key not in seen:
            seen.add(key)
            out.append(v)
    return out


def split_values(value: Any) -> List[Any]:
    """IN-list input: a JSON list, or text pasted from Excel / a column (newlines, tabs, commas or semicolons)."""
    if isinstance(value, (list, tuple)):
        items = list(value)
    else:
        items = re.split(r"[\r\n\t,;]+", str(value or ""))
    return [x.strip() if isinstance(x, str) else x for x in items if not (isinstance(x, str) and not x.strip()) and x is not None]


# ---- SQL generation ---------------------------------------------------------------------------------------------------------------
class _Binds:
    def __init__(self):
        self.values: Dict[str, Any] = {}

    def add(self, v: Any) -> str:
        k = f"p{len(self.values) + 1}"
        self.values[k] = v
        return f":{k}"


@dataclass
class Scope:
    """The tables of one query by alias, resolved against the dictionary."""
    by_alias: Dict[str, Table]
    prof: Profile

    def column(self, table_ref: Optional[str], column: Any) -> Tuple[str, Table, Column]:
        c = ident(column, "column")
        if table_ref:
            a = str(table_ref).strip().upper()
            t = self.by_alias.get(a) or next((t for al, t in self.by_alias.items() if t.name == a or t.full == a), None)
            if t is None:
                raise QbError(f"table {table_ref!r} is not part of this query")
            alias = a if a in self.by_alias else next(al for al, x in self.by_alias.items() if x is t)
        elif len(self.by_alias) == 1:
            alias, t = next(iter(self.by_alias.items()))
        else:
            raise QbError(f"column {c}: say which table it belongs to")
        col = t.columns.get(c)
        if col is None:
            raise QbError(f"{t.name} has no column {c}")
        if not self.prof.allows_column(t, c):
            raise QbError(f"column {t.name}.{c} is not available here")
        return f"{alias}.{c}", t, col


NEGATIVE_OPS = ("!=", "NOT IN", "NOT LIKE", "NOT BETWEEN")


def _condition(cond: dict, scope: Scope, binds: _Binds) -> str:
    """One condition. A negative condition ('is not', 'is none of', 'does not match', 'not between') on a column that can be empty
    also returns the empty rows: a row whose value is NULL is not equal to the value either, so 'X is not 5' and 'X is 5' together
    always cover every row (plain SQL would silently drop the NULL rows from both)."""
    sql, col, op, ref = _condition_sql(cond, scope, binds)
    if op in NEGATIVE_OPS and col.nullable:
        return f"({sql} OR {ref} IS NULL)"
    return sql


def _condition_sql(cond: dict, scope: Scope, binds: _Binds) -> Tuple[str, Column, str, str]:
    op = str(cond.get("operator") or "").strip().upper()
    if op == "<>":
        op = "!="
    if op not in ALL_OPS:
        raise QbError(f"unknown operator {cond.get('operator')!r}")
    ref, _t, col = scope.column(cond.get("table"), cond.get("column"))
    if op not in operators_for(col.kind):
        raise QbError(f"{op} cannot be used with {col.name} ({col.data_type})")
    if op in NULL_OPS:
        return f"{ref} {op}", col, op, ref
    v = cond.get("value")
    if col.kind in ("date", "datetime") and op in CMP + RANGE_OPS:
        lo, hi = (v if isinstance(v, (list, tuple)) and len(v) == 2 else (v, cond.get("value2"))) if op in RANGE_OPS else (v, None)
        if op in RANGE_OPS and isinstance(v, (list, tuple)) and len(v) != 2:
            raise QbError(f"{col.name}: {op} needs a 'from' and a 'to' value")
        d = _date_condition(op, ref, lo, hi, col, binds)
        if d is not None:
            return d, col, op, ref
    if op in LIST_OPS:
        vals = _dedupe([coerce(x, col) for x in split_values(v)])
        if not vals:
            raise QbError(f"{col.name}: give at least one value for {op}")
        if len(vals) > MAX_IN_VALUES:
            raise QbError(f"{col.name}: at most {MAX_IN_VALUES} values in one list")
        return f"{ref} {op} ({', '.join(binds.add(x) for x in vals)})", col, op, ref
    if op in RANGE_OPS:
        if isinstance(v, (list, tuple)):
            if len(v) != 2:
                raise QbError(f"{col.name}: {op} needs a 'from' and a 'to' value")
            lo, hi = v
        else:
            lo, hi = v, cond.get("value2")
        return f"{ref} {op} {binds.add(coerce(lo, col))} AND {binds.add(coerce(hi, col))}", col, op, ref
    if op in ("CONTAINS", "STARTS WITH", "ENDS WITH"):
        s = _like_escape(str(coerce(v, col)))
        pat = {"CONTAINS": f"%{s}%", "STARTS WITH": f"{s}%", "ENDS WITH": f"%{s}"}[op]
        return f"{ref} LIKE {binds.add(pat)} ESCAPE '\\'", col, op, ref
    if op in ("LIKE", "NOT LIKE"):
        return f"{ref} {op} {binds.add(coerce(v, col))}", col, op, ref          # the user's own % and _ wildcards
    return f"{ref} {op} {binds.add(coerce(v, col))}", col, op, ref


def _group(g: dict, scope: Scope, binds: _Binds, depth: int, counter: List[int]) -> str:
    if depth > MAX_DEPTH:
        raise QbError(f"condition groups can be nested at most {MAX_DEPTH} deep")
    op = str(g.get("op") or g.get("operator") or "AND").strip().upper()
    if op not in ("AND", "OR"):
        raise QbError("a group joins its conditions with AND or OR")
    parts = []
    for it in g.get("items") or g.get("conditions") or []:
        if not isinstance(it, dict):
            raise QbError("a condition must be an object")
        if it.get("disabled"):
            continue
        if "items" in it or "conditions" in it:
            sub = _group(it, scope, binds, depth + 1, counter)
            if sub:
                parts.append(f"({sub})")
        else:
            counter[0] += 1
            if counter[0] > MAX_CONDITIONS:
                raise QbError(f"at most {MAX_CONDITIONS} conditions in one query")
            parts.append(_condition(it, scope, binds))
    out = f" {op} ".join(parts)
    # "exclude these" is the exact complement of the group: rows where the group is unknown (NULLs) are kept too, which NOT (...) would drop
    return f"CASE WHEN ({out}) THEN 1 ELSE 0 END = 0" if out and g.get("negate") else out


def check_filter_shape(g: Any, depth: int = 1, counter: Optional[List[int]] = None) -> dict:
    """Structural check of a stored filter (before the column types are known): groups, operators and names only. Returns a clean copy."""
    counter = counter if counter is not None else [0]
    if not isinstance(g, dict):
        raise QbError("a condition group must be an object")
    if depth > MAX_DEPTH:
        raise QbError(f"condition groups can be nested at most {MAX_DEPTH} deep")
    op = str(g.get("op") or "AND").upper()
    if op not in ("AND", "OR"):
        raise QbError("a group joins its conditions with AND or OR")
    items = []
    for it in g.get("items") or []:
        if isinstance(it, dict) and "items" in it:
            items.append(check_filter_shape(it, depth + 1, counter))
            continue
        if not isinstance(it, dict):
            raise QbError("a condition must be an object")
        counter[0] += 1
        if counter[0] > MAX_CONDITIONS:
            raise QbError(f"at most {MAX_CONDITIONS} conditions")
        o = str(it.get("operator") or "").upper()
        if o not in ALL_OPS:
            raise QbError(f"unknown operator {it.get('operator')!r}")
        c = {"column": ident(it.get("column"), "column"), "operator": o}
        if it.get("table"):
            c["table"] = str(it["table"])[:130]
        for k in ("value", "value2"):
            v = it.get(k)
            if v is not None:
                if isinstance(v, list):
                    if len(v) > MAX_IN_VALUES:
                        raise QbError(f"at most {MAX_IN_VALUES} values in one list")
                    v = [str(x)[:MAX_VALUE_LEN] if not isinstance(x, (int, float)) else x for x in v]
                elif not isinstance(v, (int, float)):
                    v = str(v)[:MAX_VALUE_LEN * 4]
                c[k] = v
        items.append(c)
    out = {"op": op, "items": items}
    if g.get("negate"):
        out["negate"] = True
    return out


def build_filter(filters: Optional[dict], scope: Scope, binds: Optional[_Binds] = None) -> Tuple[str, Dict[str, Any]]:
    """The WHERE part only (no 'WHERE'), for callers that already have their own SELECT. ('', {}) = no filter."""
    b = binds or _Binds()
    if not filters:
        return "", b.values
    return _group(filters, scope, b, 1, [0]), b.values


@dataclass
class Built:
    sql: str
    binds: Dict[str, Any]
    columns: List[dict]            # [{"key": "P.CISIN", "table": ..., "column": ..., "type": ..., "kind": ...}]
    limit: int
    offset: int
    count_sql: Optional[str] = None


def resolve_tables(defn: dict, catalog: Dict[str, Table], prof: Profile) -> Dict[str, Table]:
    tables = defn.get("tables") or []
    if not tables:
        raise QbError("pick a table first")
    if len(tables) > (MAX_TABLES if prof.multi_table else 1):
        raise QbError("only one table can be used here" if not prof.multi_table else f"at most {MAX_TABLES} tables in one query")
    out: Dict[str, Table] = {}
    for i, t in enumerate(tables):
        name = str((t or {}).get("name") or "").strip().upper()
        if "." in name:
            ident(name.split(".", 1)[0], "owner"); ident(name.split(".", 1)[1], "table")
        else:
            ident(name, "table")
        tab = catalog.get(name) or next((x for x in catalog.values() if x.name == name), None)
        if tab is None or not prof.allows_table(tab):
            raise QbError(f"table {name} is not available")
        alias = str((t or {}).get("alias") or f"T{i + 1}").strip().upper()
        if not _ALIAS.match(alias) or alias in out:
            raise QbError(f"alias {alias!r} is not valid or used twice")
        out[alias] = tab
    return out


def build_select(defn: dict, catalog: Dict[str, Table], relations: Sequence[Relation], prof: Profile) -> Built:
    """The complete, validated SELECT for a definition. ``catalog`` maps 'OWNER.TABLE' (and bare names) to Table with its columns."""
    by_alias = resolve_tables(defn, catalog, prof)
    scope = Scope(by_alias, prof)
    binds = _Binds()

    # columns -- never SELECT *: an empty selection means "every allowed column of the first table"
    sel = defn.get("select") or []
    if len(sel) > MAX_SELECT:
        raise QbError(f"at most {MAX_SELECT} columns")
    cols: List[dict] = []
    if not sel:
        alias, t = next(iter(by_alias.items()))
        sel = [{"table": alias, "column": c} for c in t.columns if prof.allows_column(t, c)][:MAX_SELECT]
    seen = set()
    for s in sel:
        ref, t, col = scope.column(s.get("table"), s.get("column"))
        if ref in seen:
            continue
        seen.add(ref)
        cols.append({"key": ref, "table": t.name, "owner": t.owner, "column": col.name, "type": col.data_type, "kind": col.kind})

    # joins: only along relations from the dictionary or approved by an administrator -- never guessed from similar names
    aliases = list(by_alias)
    from_sql = f"{by_alias[aliases[0]].full} {aliases[0]}"
    joined = {aliases[0]}
    joins = defn.get("joins") or []
    if len(aliases) > 1 and not prof.joins:
        raise QbError("joins are not available here")
    for j in joins:
        l, r = str(j.get("left") or "").upper(), str(j.get("right") or "").upper()
        if l not in by_alias or r not in by_alias:
            raise QbError("a join refers to a table that is not in the query")
        jt = str(j.get("type") or "INNER").upper()
        if jt not in ("INNER", "LEFT"):
            raise QbError("joins are INNER or LEFT")
        tl, tr = by_alias[l], by_alias[r]
        cands = [x for x in relations if {x.left, x.right} == {tl.full, tr.full}]
        if j.get("relation"):
            cands = [x for x in cands if x.name == j["relation"]]
        if not cands:
            raise QbError(f"no known relationship between {tl.name} and {tr.name}: an administrator can approve one (QB_RELATIONS)")
        if len(cands) > 1:
            raise QbError(f"{tl.name} and {tr.name} are related in more than one way: choose the relationship")
        rel = cands[0]
        new = r if l in joined else l
        if new in joined or (l not in joined and r not in joined):
            raise QbError("join the tables one after another, each to one already in the query")
        la, ra = (l, r) if rel.left == tl.full else (r, l)
        on = " AND ".join(f"{la}.{a} = {ra}.{b}" for a, b in zip(rel.left_cols, rel.right_cols))
        from_sql += f" {'LEFT OUTER' if jt == 'LEFT' else 'INNER'} JOIN {by_alias[new].full} {new} ON {on}"
        joined.add(new)
    if joined != set(aliases):
        missing = ", ".join(by_alias[a].name for a in aliases if a not in joined)
        raise QbError(f"say how {missing} is joined to the other tables")

    where, _ = build_filter(defn.get("filters"), scope, binds)

    order = []
    for o in (defn.get("order_by") or [])[:5]:
        ref, _t, col = scope.column(o.get("table"), o.get("column"))
        if col.data_type.upper().startswith(("CLOB", "NCLOB", "BLOB", "LONG")):
            raise QbError(f"cannot sort by {col.name} ({col.data_type})")
        order.append(f"{ref} {'DESC' if str(o.get('dir') or '').upper() == 'DESC' else 'ASC'}")

    cap = min(prof.max_rows, HARD_ROW_CAP)
    try:
        limit = int(defn.get("limit") or cap)
        offset = int(defn.get("offset") or 0)
    except (TypeError, ValueError):
        raise QbError("limit and offset are whole numbers")
    limit = max(1, min(limit, cap))
    offset = max(0, min(offset, cap))
    inner = f"SELECT {', '.join(c['key'] for c in cols)} FROM {from_sql}" + (f" WHERE {where}" if where else "") + (f" ORDER BY {', '.join(order)}" if order else "")
    # ROWNUM paging works on every Oracle version the app supports (11g included, where FETCH FIRST does not exist)
    sql = f"SELECT * FROM ({inner}) WHERE ROWNUM <= {offset + limit + 1}"
    count_sql = f"SELECT COUNT(*) FROM {from_sql}" + (f" WHERE {where}" if where else "")
    return Built(sql=sql, binds=binds.values, columns=cols, limit=limit, offset=offset, count_sql=count_sql)


def describe(defn: dict) -> str:
    """A short human summary for logs and the audit trail (no values)."""
    ts = ",".join(str(t.get("name")) for t in defn.get("tables") or [])
    return f"tables={ts} select={len(defn.get('select') or [])}"


# ---- administrator-approved relations (when the schema has no foreign key) ---------------------------------------------------------
def approved_relations(raw: Optional[str]) -> List[Relation]:
    """QB_RELATIONS: [{"name": "POS_TO_INSTR", "left": "OWNER.NSC_TCCPOSITIONS", "left_columns": ["CISIN"],
                       "right": "OWNER.NSC_TVALREF", "right_columns": ["CVAL"]}]"""
    if not raw or not raw.strip():
        return []
    try:
        items = json.loads(raw)
        out = []
        for i, r in enumerate(items):
            lc = tuple(ident(c, "column") for c in r["left_columns"])
            rc = tuple(ident(c, "column") for c in r["right_columns"])
            if not lc or len(lc) != len(rc):
                raise QbError("left_columns and right_columns must have the same length")
            for side in ("left", "right"):
                for part in str(r[side]).split("."):
                    ident(part, side)
            out.append(Relation(str(r.get("name") or f"APPROVED_{i + 1}")[:60], str(r["left"]).upper(), lc, str(r["right"]).upper(), rc, "approved"))
        return out
    except (ValueError, KeyError, TypeError) as e:
        logger.warning("QB_RELATIONS ignored: %s", e)
        return []


# ---- metadata from Oracle (cached) ---------------------------------------------------------------------------------------------------
META_TTL_S = float(os.getenv("QB_META_TTL_S", "600"))
_cache: Dict[str, Tuple[float, Any]] = {}


def _cached(key: str):
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < META_TTL_S:
        return hit[1]
    return None


def _store(key: str, v: Any) -> Any:
    if len(_cache) > 2000:
        _cache.clear()
    _cache[key] = (time.monotonic(), v)
    return v


def _fp(creds) -> str:
    from cache import fingerprint
    return fingerprint(creds.user, creds.password, creds.dsn)


async def _run(creds, sql: str, params: Optional[dict] = None, timeout_ms: Optional[int] = None, info: Optional[dict] = None):
    import oracle_refdata as ora
    return await ora._execute_query(creds, sql, params, info=info, timeout_ms=timeout_ms or DEFAULT_TIMEOUT_MS)


async def find_tables(creds, text: str, prof: Profile, limit: int = 80) -> List[dict]:
    t = re.sub(r"[^A-Za-z0-9_$#.]", "", text or "").upper()
    if prof.tables is not None:                                    # a fixed list: no dictionary search needed
        names = [x for x in prof.tables if t in x]
        rows = await _run(creds, "SELECT owner, table_name, 'table' FROM all_tables WHERE table_name IN ("
                          + ", ".join(f":t{i}" for i in range(len(names))) + ")", {f"t{i}": n for i, n in enumerate(names)}) if names else []
    else:
        key = f"{_fp(creds)}:tables:{t}"
        hit = _cached(key)
        if hit is not None:
            return hit
        owner, name = (t.split(".", 1) + [""])[:2] if "." in t else (None, t)
        like = "%" + name.replace("_", "\\_") + "%"
        sql = ("SELECT * FROM (SELECT o.owner, o.table_name, o.kind, c.comments FROM (SELECT owner, table_name, 'table' AS kind FROM all_tables "
               "UNION ALL SELECT owner, view_name, 'view' FROM all_views) o LEFT JOIN all_tab_comments c ON c.owner = o.owner AND c.table_name = o.table_name "
               "WHERE o.table_name LIKE :q ESCAPE '\\'" + (" AND o.owner = :o" if owner else "")
               + f" ORDER BY (CASE WHEN o.owner = USER THEN 0 ELSE 1 END), o.owner, o.table_name) WHERE ROWNUM <= {int(limit) * 2}")
        rows = await _run(creds, sql, {"q": like, **({"o": owner} if owner else {})})
    out = []
    for r in rows:
        tb = Table(str(r[0]), str(r[1]), kind=str(r[2]), comment=(str(r[3]) if len(r) > 3 and r[3] else None))
        if prof.allows_table(tb):
            out.append({"owner": tb.owner, "name": tb.name, "full": tb.full, "kind": tb.kind, "comment": tb.comment})
    out = out[:limit]
    if prof.tables is None:
        _store(f"{_fp(creds)}:tables:{t}", out)
    return out


async def table_meta(creds, full_or_name: str) -> Table:
    n = full_or_name.strip().upper()
    owner, name = (n.split(".", 1) if "." in n else (None, n))
    ident(name, "table")
    if owner:
        ident(owner, "owner")
    key = f"{_fp(creds)}:cols:{owner or ''}:{name}"
    hit = _cached(key)
    if hit is not None:
        return hit
    if not owner:
        r = await _run(creds, "SELECT MIN(owner) KEEP (DENSE_RANK FIRST ORDER BY CASE WHEN owner = USER THEN 0 ELSE 1 END) FROM all_tab_columns WHERE table_name = :t", {"t": name})
        owner = str(r[0][0]) if r and r[0] and r[0][0] else None
        if not owner:
            raise QbError(f"table {name} is not visible to this database account")
    rows = await _run(creds, "SELECT c.column_name, c.data_type, c.nullable, m.comments FROM all_tab_columns c LEFT JOIN all_col_comments m "
                             "ON m.owner = c.owner AND m.table_name = c.table_name AND m.column_name = c.column_name "
                             "WHERE c.owner = :o AND c.table_name = :t ORDER BY c.column_id", {"o": owner, "t": name})
    if not rows:
        raise QbError(f"table {owner}.{name} is not visible to this database account")
    t = Table(owner, name, {str(r[0]): Column(str(r[0]), str(r[1]), str(r[2] or "Y") == "Y", (str(r[3]) if r[3] else None)) for r in rows})
    return _store(key, t)


async def relations_for(creds, tables: Sequence[Table]) -> List[Relation]:
    """Foreign keys between the given tables (from ALL_CONSTRAINTS) plus the administrator-approved ones."""
    approved = approved_relations(os.getenv("QB_RELATIONS") or await _cfg("QB_RELATIONS"))
    fulls = {t.full for t in tables}
    out = [r for r in approved if r.left in fulls and r.right in fulls]
    if len(tables) < 2:
        return out
    key = f"{_fp(creds)}:rel:{','.join(sorted(fulls))}"
    hit = _cached(key)
    if hit is not None:
        return hit + out
    names = sorted({t.name for t in tables})
    binds = {f"t{i}": n for i, n in enumerate(names)}
    inn = ", ".join(f":t{i}" for i in range(len(names)))
    try:
        rows = await _run(creds, "SELECT c.constraint_name, c.owner, c.table_name, cc.column_name, r.owner, r.table_name, rc.column_name, cc.position "
                                 "FROM all_constraints c JOIN all_cons_columns cc ON cc.owner = c.owner AND cc.constraint_name = c.constraint_name "
                                 "JOIN all_constraints r ON r.owner = c.r_owner AND r.constraint_name = c.r_constraint_name "
                                 "JOIN all_cons_columns rc ON rc.owner = r.owner AND rc.constraint_name = r.constraint_name AND rc.position = cc.position "
                                 f"WHERE c.constraint_type = 'R' AND c.table_name IN ({inn}) AND r.table_name IN ({inn}) ORDER BY c.constraint_name, cc.position", binds)
    except Exception as e:                 # dictionary views not readable: approved relations still work
        logger.info("foreign keys unavailable: %s", e)
        rows = []
    fks: Dict[str, Relation] = {}
    for name, o, t, col, ro, rt, rcol, _pos in rows:
        l, r = f"{o}.{t}", f"{ro}.{rt}"
        if l not in fulls or r not in fulls:
            continue
        rel = fks.get(name) or Relation(str(name), l, (), r, ())
        rel.left_cols += (str(col),)
        rel.right_cols += (str(rcol),)
        fks[name] = rel
    _store(key, list(fks.values()))
    return list(fks.values()) + out


async def _cfg(key: str) -> str:
    try:
        import app_config
        return await app_config.get_config(key)
    except Exception:
        return ""


async def catalog_for(creds, defn: dict) -> Dict[str, Table]:
    cat: Dict[str, Table] = {}
    for t in defn.get("tables") or []:
        tab = await table_meta(creds, str((t or {}).get("name") or ""))
        cat[tab.full] = tab
        cat.setdefault(tab.name, tab)
    return cat


async def execute(creds, defn: dict, prof: Profile, want_count: bool = False, timeout_ms: Optional[int] = None) -> dict:
    """Validates and runs a definition. -> {columns, rows, row_count, has_more, total?, duration_ms, sql}"""
    cat = await catalog_for(creds, defn)
    tabs = list({id(t): t for t in cat.values()}.values())
    rels = await relations_for(creds, tabs) if len(tabs) > 1 else []
    b = build_select(defn, cat, rels, prof)
    t0 = time.perf_counter()
    rows = await _run(creds, b.sql, b.binds or None, timeout_ms)
    page = rows[b.offset:b.offset + b.limit]
    has_more = len(rows) > b.offset + b.limit
    out = {"columns": b.columns, "rows": [[_json(v) for v in r] for r in page], "row_count": len(page), "offset": b.offset, "limit": b.limit,
           "has_more": has_more, "sql": b.sql, "duration_ms": 0}
    if want_count and b.count_sql:
        c = await _run(creds, b.count_sql, b.binds or None, timeout_ms)
        out["total"] = int(c[0][0]) if c and c[0] else 0
    out["duration_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return out


def _json(v: Any) -> Any:
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return v if abs(v) < 2 ** 53 else str(v)            # the browser would round larger integers
    if isinstance(v, float):
        return v
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat(sep=" ") if isinstance(v, datetime) else v.isoformat()
    if isinstance(v, (bytes, bytearray)):
        return v.hex()
    return str(v)


async def distinct_values(creds, table: str, column: str, prof: Profile, q: str = "", scan: int = 20000, limit: int = 50) -> List[Any]:
    """Values for a searchable dropdown, from a BOUNDED scan (the first ``scan`` rows), cached: never a full DISTINCT over a big table."""
    tab = await table_meta(creds, table)
    if not prof.allows_table(tab):
        raise QbError(f"table {tab.name} is not available")
    col = tab.columns.get(ident(column, "column"))
    if col is None or not prof.allows_column(tab, col.name):
        raise QbError(f"{tab.name} has no column {column}")
    if col.data_type.upper().startswith(("CLOB", "NCLOB", "BLOB", "LONG")):
        return []
    key = f"{_fp(creds)}:dv:{tab.full}:{col.name}:{q}"
    hit = _cached(key)
    if hit is not None:
        return hit
    p: Dict[str, Any] = {}
    filt = ""
    if q:
        filt = f" AND UPPER(TO_CHAR({col.name})) LIKE :q ESCAPE '\\'"
        p["q"] = "%" + _like_escape(q.upper()) + "%"
    sql = (f"SELECT * FROM (SELECT DISTINCT v FROM (SELECT {col.name} AS v FROM {tab.full} WHERE ROWNUM <= {int(scan)}{filt}) WHERE v IS NOT NULL ORDER BY v) "
           f"WHERE ROWNUM <= {int(limit)}")
    rows = await _run(creds, sql, p or None, 8000)
    return _store(key, [_json(r[0]) for r in rows])
