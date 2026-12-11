"""Expected database values: after a run, read the configured table column from the user's own Oracle connection and compare it with
what the person said it should be.  Only identifiers that passed the validator reach the SQL text; the key value is a bind variable,
and the statement is always one SELECT with a row cap."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import List

MAX_ROWS = 200


def _same(actual: str, expected: str) -> bool:
    if actual == expected:
        return True
    try:
        return Decimal(actual) == Decimal(expected)       # 10 == 10.00
    except (InvalidOperation, ValueError):
        return False


_QUERY_OK = re.compile(r"^\s*(select|with)\b", re.I)
_QUERY_BAD = re.compile(r"\b(for\s+update|into|dbms_\w+|utl_\w+|execute\s+immediate)\b|;", re.I)


def clean_query(q: str) -> str:
    """The person's own SELECT: one read-only statement.  Trailing ';' is dropped; anything that writes, locks or calls the DBMS_/UTL_ packages is refused."""
    t = (q or "").strip().rstrip(";").strip()
    if not t:
        raise ValueError("the query is empty")
    if len(t) > 2000:
        raise ValueError("the query is at most 2000 characters")
    if not _QUERY_OK.match(t):
        raise ValueError("the query must be a SELECT (or WITH ... SELECT)")
    if _QUERY_BAD.search(t):
        raise ValueError("only one plain SELECT is allowed (no ';', FOR UPDATE, INTO, DBMS_ / UTL_ calls)")
    return t


def build_sql(entry: dict) -> str:
    if entry.get("query"):
        return f"SELECT * FROM ({clean_query(entry['query'])}) WHERE ROWNUM <= {MAX_ROWS + 1}"
    inner = f"SELECT {entry['column']} FROM {entry['table']}"
    if entry.get("key_column"):
        inner += f" WHERE {entry['key_column']} = :kv"
    return f"SELECT * FROM ({inner}) WHERE ROWNUM <= {MAX_ROWS + 1}"


async def check_one(creds, entry: dict, execute) -> dict:
    out = {"label": entry.get("label"), "query": entry.get("query"), "table": entry.get("table"), "column": entry.get("column"), "key_column": entry.get("key_column"),
           "key_value": entry.get("key_value"), "after_order": entry.get("after_order"), "expected": entry["expected"], "actual": [], "rows": 0, "result": "error", "error": None}
    if entry.get("filter"):
        out["where_text"] = entry.get("where_text")
    try:
        if entry.get("filter"):
            # Visual Query Builder conditions: validated against the live dictionary, every value a bind variable
            import query_builder as Q
            tab = await Q.table_meta(creds, entry["table"])
            built = Q.build_select({"tables": [{"name": tab.full, "alias": "T1"}], "select": [{"table": "T1", "column": entry["column"]}],
                                    "filters": entry["filter"], "limit": MAX_ROWS + 1}, {tab.full: tab, tab.name: tab}, [], Q.PROFILES["scenario"])
            rows = await execute(creds, built.sql, built.binds or None)
        else:
            params = {"kv": entry.get("key_value") or ""} if entry.get("key_column") and not entry.get("query") else None
            rows = await execute(creds, build_sql(entry), params)
    except Exception as e:  # the first line of the Oracle message is what the person needs
        out["error"] = (str(e).splitlines() or [""])[0].strip() or e.__class__.__name__
        return out
    vals = ["" if r[0] is None else str(r[0]).strip() for r in rows]
    out["rows"] = len(vals)
    distinct: List[str] = []
    for v in vals:
        if v not in distinct:
            distinct.append(v)
    out["actual"] = distinct[:5]
    out["capped"] = len(vals) > MAX_ROWS
    if not vals:
        out["result"] = "no rows"
    else:
        out["result"] = "pass" if all(_same(v, entry["expected"]) for v in vals) else "fail"
    return out


async def run_checks(user_id: int, entries: List[dict], execute=None, creds=None) -> dict:
    """-> {"ok": bool, "results": [...], "error": str|None}.  ``execute``/``creds`` are injectable for tests."""
    if not entries:
        return {"ok": True, "results": [], "error": None}
    if creds is None:
        from routers.oracle import _get_user_oracle_creds
        creds = await _get_user_oracle_creds(user_id)
        if creds is None:
            return {"ok": False, "results": [], "error": "No ACTIVE database configuration for your account: add one in the Configuration tab and mark it active."}
    if execute is None:
        from oracle_refdata import _execute_query as execute
    res = [await check_one(creds, e, execute) for e in entries]
    return {"ok": all(r["result"] == "pass" for r in res), "results": res, "error": None}


# ---- the schema browser: find a table by (part of) its name, then pick its column ------------------------------------
def split_table(name: str) -> tuple:
    t = (name or "").strip().upper()
    if "." in t:
        o, n = t.split(".", 1)
        return o, n
    return None, t


async def find_tables(creds, text: str, execute) -> List[dict]:
    t = re.sub(r"[^A-Za-z0-9_$#.]", "", text or "").upper()
    if len(t) < 2:
        raise ValueError("type at least 2 characters of the table name")
    owner, name = split_table(t)
    like = "%" + name.replace("_", "\\_") + "%"
    sql = ("SELECT * FROM (SELECT owner, table_name, kind FROM (SELECT owner, table_name, 'table' AS kind FROM all_tables "
           "UNION ALL SELECT owner, view_name, 'view' FROM all_views) WHERE table_name LIKE :q ESCAPE '\\'"
           + (" AND owner = :o" if owner else "") + " ORDER BY (CASE WHEN owner = USER THEN 0 ELSE 1 END), owner, table_name) WHERE ROWNUM <= 60")
    p = {"q": like, **({"o": owner} if owner else {})}
    rows = await execute(creds, sql, p)
    return [{"owner": r[0], "table": r[1], "kind": r[2], "name": f"{r[0]}.{r[1]}"} for r in rows]


async def find_columns(creds, table: str, execute) -> List[dict]:
    owner, name = split_table(table)
    if not name:
        raise ValueError("table name missing")
    sql = "SELECT column_name, data_type FROM all_tab_columns WHERE table_name = :t" + (" AND owner = :o" if owner else " AND owner = USER") + " ORDER BY column_id"
    rows = await execute(creds, sql, {"t": name, **({"o": owner} if owner else {})})
    if not rows and not owner:       # not in the user's own schema: any visible owner
        rows = await execute(creds, "SELECT column_name, data_type FROM all_tab_columns WHERE table_name = :t ORDER BY owner, column_id", {"t": name})
    return [{"column": r[0], "type": r[1]} for r in rows]
