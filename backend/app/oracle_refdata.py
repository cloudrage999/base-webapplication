"""
oracle_refdata.py
==================
Read-only reference-data bridge to Oracle 11.2, used by the Generate Orders
tab.

Design principles (revised — per-user credentials, no shared state):
- Each user has their OWN Oracle DB config (see models.UserDbConfig),
  independent of every other user. There is no global/shared Oracle
  connection of any kind.
- SCALABILITY UPDATE (2026-08): queries now go through a small connection
  pool PER DISTINCT CREDENTIAL SET (see _get_pool/_oracle_pools below),
  not a fresh connect-per-query. Isolation is still absolute -- two
  different users (or the same user's two different saved DB configs)
  NEVER share a pool or a connection -- this only removes the repeated
  TCP+login cost of the SAME user's own repeated queries, which matters
  now that Market View polls continuously (every MARKET_VIEW_POLL_SECONDS)
  for as long as an instrument is open, for potentially many concurrent
  users. See the comment above _oracle_pools for the full reasoning.
- No server-side caching (Redis or otherwise) of instrument/broker/position
  data any more, for the same reason: two different users could have
  entirely different DB targets, so a shared cache would either leak one
  user's data into another's view or just be wrong. Every "Load" press
  queries Oracle live, directly, scoped to that request's user.
- python-oracledb THICK mode is required: Oracle 11.2 only speaks the older
  wire protocol that Thin mode (12.1+) doesn't support. This is a one-time,
  process-wide initialization (not credential-specific), so it's still
  shared safely across all users -- see ensure_thick_mode() below.
- Read-only credentials only. Every query below is a plain SELECT of EXACTLY
  the columns needed -- nothing more, per instruction.
"""

import asyncio
import concurrent.futures
import decimal
import logging
import os
import re
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
import cache as _cache
_REF_CACHE_SECONDS = int(os.getenv("ORACLE_REF_CACHE_SECONDS", "120"))

try:
    import oracledb
except ImportError:
    oracledb = None
    logger.warning("python-oracledb not installed -- reference-data features disabled")

ORACLE_INSTANT_CLIENT_DIR = os.getenv("ORACLE_INSTANT_CLIENT_DIR", "/opt/oracle/instantclient")

# ── Process-wide Thick-mode initialization ──────────────────────────────────
# python-oracledb defaults to Thin mode, which cannot talk to Oracle 11.2
# and also raises DPY-4027 for DSNs that aren't plain host:port/service
# strings. Thick mode fixes both, and can only be enabled ONCE per process
# -- this is the one piece of state genuinely safe to share across every
# user, since it has nothing to do with which DB or credentials any
# individual user configured.
_client_mode: Optional[str] = None          # "thick" | "thin" once decided (per process, cannot change afterwards)
_client_note: str = ""
_client_version: str = ""


def _client_dirs() -> list:
    """Where an Oracle Instant Client may be, in order: ORACLE_INSTANT_CLIENT_DIR, the image's /opt/oracle/instantclient, any
    instantclient_* folder in the usual places (Linux, Windows, macOS), then the system loader path (PATH / LD_LIBRARY_PATH)."""
    import glob
    out = [ORACLE_INSTANT_CLIENT_DIR]
    pats = ["/opt/oracle/instantclient*", "/usr/lib/oracle/*/client64/lib", os.path.expanduser("~/instantclient*"),
            os.path.expanduser("~/Downloads/instantclient*"), "C:/oracle/instantclient*", "C:/instantclient*", "C:/Program Files/Oracle/instantclient*"]
    for pat in pats:
        for d in sorted(glob.glob(pat), reverse=True):                # newest 19.x first
            if os.path.isdir(d) and d not in out:
                out.append(d)
    out = [d for d in out if d and os.path.isdir(d)]
    out.append(None)
    return out


def ensure_oracle_client() -> str:
    """Decide ONCE per process which python-oracledb driver mode is used and return it ("thick" or "thin").

    ORACLE_CLIENT_MODE = auto (default) | thick | thin
      auto  : Thick if the Oracle Instant Client libraries load (works with EVERY server from 11.2 up when the
              client is 19.x), otherwise fall back to Thin (Oracle 12.1+ only) and say so in the log / test result.
      thick : like auto but a missing client is an error (no silent fallback).
      thin  : never load the client libraries (no Instant Client needed; Oracle 12.1+ only).
    python-oracledb cannot switch modes after the first connection, which is why this runs at startup."""
    global _client_mode, _client_note, _client_version
    if _client_mode is not None:
        return _client_mode
    if oracledb is None:
        return "none"
    pref = os.getenv("ORACLE_CLIENT_MODE", "auto").strip().lower()
    if pref == "thin":
        _client_mode, _client_note = "thin", "ORACLE_CLIENT_MODE=thin"
        return _client_mode
    loaded_from, err = None, None
    for cand in _client_dirs():
        try:
            oracledb.init_oracle_client(lib_dir=cand) if cand else oracledb.init_oracle_client()
            loaded_from, err = (cand or "system library path"), None
            break
        except Exception as e:  # try the next place
            if "already been initialized" in str(e):
                loaded_from, err = (cand or "system library path"), None
                break
            err = err or e
            if "DPY-2019" in str(e) or "thin mode has already been enabled" in str(e).lower():
                break                                              # a Thin connection was made first: nothing else can work
    if loaded_from is None:
        e = err or RuntimeError("no Oracle Instant Client found")
        if pref == "thick":
            _client_note = f"Thick mode required but Instant Client failed to load: {e}"
            logger.error(_client_note)
            _client_mode = "none"
            return _client_mode
        _client_mode = "thin"
        _client_note = (f"Instant Client not usable ({str(e).splitlines()[0][:160]}); using Thin mode (Oracle 12.1+ only). "
                        f"Looked in: {', '.join(d or 'system library path' for d in _client_dirs())}. Set ORACLE_INSTANT_CLIENT_DIR to the "
                        "folder of an Oracle Instant Client 19.x to reach Oracle 11.2")
        logger.warning(_client_note)
        return _client_mode
    _client_mode = "thick"
    try:
        _client_version = ".".join(str(x) for x in oracledb.clientversion())
    except Exception:
        _client_version = ""
    _client_note = f"Instant Client loaded from {loaded_from}"
    logger.info(f"Oracle Instant Client (Thick mode) {_client_version} initialized from {loaded_from}")
    return _client_mode


def ensure_thick_mode(lib_dir: Optional[str] = None) -> bool:
    """Backward compatible name: True when the process runs in Thick mode."""
    return ensure_oracle_client() == "thick"


def client_info() -> dict:
    """What the Configuration UI shows: which driver mode this backend runs and what it can reach."""
    mode = ensure_oracle_client()
    major = None
    try:
        major = int(_client_version.split(".")[0]) if _client_version else None
    except ValueError:
        pass
    if mode == "thick":
        if major is None or major == 19 or major < 19:
            reach = "Oracle 11.2 and later"
        elif major == 21:
            reach = "Oracle 12.1 and later (a 19.x client is needed for 11.2)"
        else:
            reach = "Oracle 19 and later (a 19.x client is needed for 11.2 / 12.x)"
    elif mode == "thin":
        reach = "Oracle 12.1 and later (no Instant Client in use)"
    else:
        reach = "nothing: the Oracle client could not be initialized"
    return {"driver_mode": mode, "client_version": _client_version, "reaches": reach, "note": _client_note,
            "preference": os.getenv("ORACLE_CLIENT_MODE", "auto"), "instant_client_dir": ORACLE_INSTANT_CLIENT_DIR,
            "oracledb_version": getattr(oracledb, "__version__", "")}


# ── User-supplied WHERE-clause safety guard ─────────────────────────────────
# The Generate Orders "Positions & Accounts" query box lets the user type a
# raw WHERE-clause fragment against NSC_TCCPOSITIONS. The DB account is
# read-only, so DML/DDL would fail at the database permission level
# regardless -- this is still a defense-in-depth measure against typos or
# pasted-in bad input, failing fast with a clear message.
_SQL_UNSAFE_PATTERN = re.compile(
    r"(;|--|/\*|\*/|\bINSERT\b|\bUPDATE\b|\bDELETE\b|\bDROP\b|\bALTER\b|\bCREATE\b|"
    r"\bTRUNCATE\b|\bGRANT\b|\bREVOKE\b|\bEXEC\b|\bCALL\b|\bMERGE\b)",
    re.IGNORECASE,
)


POSITION_COLUMNS = frozenset({"CISIN", "NCPTEOMSB", "CIDADC", "SHORTSELLPOS", "OWNERSHIPPOS"})
_FILTER_TOKEN = re.compile(
    r"""\s*(?:(?P<lp>\()|(?P<rp>\))|(?P<comma>,)|(?P<op><=|>=|<>|!=|=|<|>)
        |(?P<num>-?\d+(?:\.\d+)?)|'(?P<str>(?:[^']|'')*)'|(?P<word>[A-Za-z_][A-Za-z0-9_]*))""",
    re.I | re.X)


def parse_positions_filter(text: str, max_len: int = 200, max_terms: int = 12):
    """Allow-list parser for the user-typed positions filter. Accepts only
        <COLUMN> (=|<>|!=|<|<=|>|>=) literal | [NOT] LIKE 'lit' | [NOT] IN (lit, ...) | BETWEEN lit AND lit | IS [NOT] NULL
    joined by AND / OR with optional parentheses, over the five known columns. Every literal becomes a bind variable, so
    nothing the user types is ever concatenated into SQL (no sub-selects, functions, comments, UNION, or a second statement).
    Returns (sql_fragment, binds); ("", {}) means no filter."""
    text = (text or "").strip()
    if not text:
        return "", {}
    if len(text) > max_len:
        raise ValueError(f"Query filter must be at most {max_len} characters")
    text = re.sub(r"(?i)^\s*where\b", "", text, count=1)
    toks, pos = [], 0
    while pos < len(text):
        m = _FILTER_TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if not text[pos:].strip():
                break
            raise ValueError(f"Unsupported character near position {pos + 1}: only simple column comparisons are allowed")
        pos = m.end()
        k = m.lastgroup
        toks.append((k, m.group(k)))
    out, binds, i, depth, terms = [], {}, 0, 0, 0

    def peek(n=0):
        return toks[i + n] if i + n < len(toks) else (None, None)

    def word(n=0):
        k, v = peek(n)
        return v.upper() if k == "word" else None

    def lit():
        nonlocal i
        k, v = peek()
        if k not in ("num", "str"):
            raise ValueError("Expected a number or a quoted 'text' value")
        i += 1
        name = f"pf{len(binds)}"
        binds[name] = (float(v) if "." in v else int(v)) if k == "num" else v.replace("''", "'")
        return f":{name}"

    def need(kind):
        nonlocal i
        if peek()[0] != kind:
            raise ValueError("Malformed filter")
        i += 1

    def condition():
        nonlocal i, terms
        col = word()
        if col not in POSITION_COLUMNS:
            raise ValueError(f"Unknown column; allowed: {', '.join(sorted(POSITION_COLUMNS))}")
        i += 1
        terms += 1
        if terms > max_terms:
            raise ValueError("Too many conditions")
        k, v = peek()
        if k == "op":
            i += 1
            out.append(f"{col} {v.upper()} {lit()}")
        elif word() == "LIKE" or (word() == "NOT" and word(1) == "LIKE"):
            neg = word() == "NOT"
            i += 2 if neg else 1
            out.append(f"{col} {'NOT ' if neg else ''}LIKE {lit()}")
        elif word() == "IN" or (word() == "NOT" and word(1) == "IN"):
            neg = word() == "NOT"
            i += 2 if neg else 1
            need("lp")
            items = [lit()]
            while peek()[0] == "comma":
                i += 1
                items.append(lit())
                if len(items) > 200:
                    raise ValueError("Too many values in IN (...)")
            need("rp")
            out.append(f"{col} {'NOT ' if neg else ''}IN ({', '.join(items)})")
        elif word() == "BETWEEN":
            i += 1
            lo = lit()
            if word() != "AND":
                raise ValueError("BETWEEN needs: BETWEEN a AND b")
            i += 1
            out.append(f"{col} BETWEEN {lo} AND {lit()}")
        elif word() == "IS":
            i += 1
            neg = word() == "NOT"
            if neg:
                i += 1
            if word() != "NULL":
                raise ValueError("Expected NULL after IS")
            i += 1
            out.append(f"{col} IS {'NOT ' if neg else ''}NULL")
        else:
            raise ValueError("Expected a comparison (=, <, >, LIKE, IN, BETWEEN, IS NULL) after the column")

    def expr():
        nonlocal i, depth
        while True:
            if peek()[0] == "lp":
                i += 1; depth += 1; out.append("(")
                expr()
                need("rp"); depth -= 1; out.append(")")
            else:
                condition()
            if word() in ("AND", "OR"):
                out.append(word()); i += 1
                continue
            return

    expr()
    if i != len(toks) or depth != 0:
        raise ValueError("Incomplete or unbalanced filter")
    return " ".join(out).replace("( ", "(").replace(" )", ")"), binds


def _validate_where_fragment(fragment: str) -> str:
    """Back-compat wrapper: validates with the strict parser, returns the SQL fragment (binds are dropped, so only for checks)."""
    return parse_positions_filter(fragment)[0]


_HOST_RE = re.compile(r"^[A-Za-z0-9_.\-\[\]:%]{1,255}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-$#]{1,128}$")          # service name / SID
_PATH_RE = re.compile(r"^[A-Za-z0-9_./\-]{1,255}$")
_DESC_HOST_RE = re.compile(r"\(\s*HOST\s*=\s*([^)\s]+)\s*\)\s*\(\s*PORT\s*=\s*(\d+)\s*\)", re.I)
_PORT_FIRST_RE = re.compile(r"\(\s*PORT\s*=\s*(\d+)\s*\)\s*\(\s*HOST\s*=\s*([^)\s]+)\s*\)", re.I)

CONNECT_TYPES = ("auto", "service", "sid", "dsn")
AUTH_MODES = ("default", "sysdba", "sysoper", "sysbackup", "sysdg", "syskm", "sysasm")   # = SQL Developer's "Role"
CLIENT_MODES = ("auto", "thin", "thick")
PROTOCOLS = ("tcp", "tcps")


def build_descriptor(host: str, port: int, *, service: Optional[str] = None, sid: Optional[str] = None,
                     protocol: str = "tcp", ssl_server_dn_match: bool = True,
                     wallet_location: Optional[str] = None, timeout: int = 10) -> str:
    """Full connect descriptor. Works in Thin AND Thick mode, for service names AND SIDs (the old
    `host:port:sid` shorthand is not understood by Thin mode)."""
    if not _HOST_RE.match(host or ""):
        raise ValueError("Invalid host name / address")
    if not 1 <= int(port) <= 65535:
        raise ValueError("Invalid port")
    name = service or sid
    if not name or not _NAME_RE.match(name):
        raise ValueError("Service name / SID is empty or contains invalid characters")
    protocol = (protocol or "tcp").lower()
    if protocol not in PROTOCOLS:
        raise ValueError("Protocol must be tcp or tcps")
    cd = f"(SERVICE_NAME={service})" if service else f"(SID={sid})"
    sec = ""
    if protocol == "tcps":
        parts = [f"(SSL_SERVER_DN_MATCH={'ON' if ssl_server_dn_match else 'OFF'})"]
        if wallet_location:
            if not _PATH_RE.match(wallet_location):
                raise ValueError("Wallet location contains invalid characters")
            parts.append(f"(MY_WALLET_DIRECTORY={wallet_location})")
        sec = f"(SECURITY={''.join(parts)})"
    t = max(1, min(int(timeout or 10), 120))
    return (f"(DESCRIPTION=(CONNECT_TIMEOUT={t})(TRANSPORT_CONNECT_TIMEOUT={t})"
            f"(ADDRESS=(PROTOCOL={protocol.upper()})(HOST={host})(PORT={int(port)}))(CONNECT_DATA={cd}){sec})")


def build_oracle_dsn(db_server_ip: str, db_port: int, db_name: str, db_sid: Optional[str]) -> str:
    """Legacy helper: SID wins when given, else service name."""
    return build_descriptor(db_server_ip, db_port or 1521, service=None if db_sid else db_name, sid=db_sid or None)


def dsn_endpoints(dsn: str) -> List[Tuple[str, int]]:
    """(host, port) pairs a DSN would contact -- for the TCP pre-check and the internal-target guard.
    A bare TNS alias (resolved by tnsnames.ora) yields []."""
    eps = [(h, int(p)) for h, p in _DESC_HOST_RE.findall(dsn)] + [(h, int(p)) for p, h in _PORT_FIRST_RE.findall(dsn)]
    if eps or dsn.strip().startswith("("):
        return eps
    d = re.sub(r"^[a-z]+://", "", dsn.strip(), flags=re.I).split("?")[0].split("/")[0]
    if not d or not ("/" in dsn or ":" in d):
        return []                                  # bare alias
    out = []
    for part in d.split(","):
        m = re.match(r"^([^:\s]+)(?::(\d+))?$", part.strip())
        if m:
            out.append((m.group(1), int(m.group(2) or 1521)))
    return out


class UserOracleCredentials:
    """Plain container for one user's DB connection details, decrypted and
    ready to use. Callers build this from models.UserDbConfig + the app's
    Fernet key, then pass it into every query method below -- nothing is
    stored on this module between calls.

    connect_type: auto    = SID if one is given, else service name (db_name)   [the historical behaviour]
                  service = always db_name as service name      sid = always the SID field
                  dsn     = use `dsn_override` verbatim: a full (DESCRIPTION=...) descriptor, an Easy Connect string
                            (host:port/service, tcps://host:port/service, SCAN / multi-host...) or a tnsnames.ora alias
    auth_mode:    default | sysdba | sysoper | sysbackup | sysdg | syskm | sysasm   (privileged logins use a standalone connection, not a pool)"""
    __slots__ = ("dsn", "user", "password", "host", "port", "connect_type", "name", "auth_mode", "client_mode",
                 "protocol", "connect_timeout")

    def __init__(self, db_server_ip: str, db_port: int, db_name: str,
                 db_sid: Optional[str], db_username: str, db_password: str, *,
                 connect_type: str = "auto", dsn_override: Optional[str] = None, auth_mode: str = "default",
                 client_mode: str = "auto", protocol: str = "tcp", ssl_server_dn_match: bool = True,
                 wallet_location: Optional[str] = None, connect_timeout: int = 10):
        connect_type = (connect_type or "auto").lower()
        auth_mode = (auth_mode or "default").lower()
        client_mode = (client_mode or "auto").lower()
        if connect_type not in CONNECT_TYPES:
            raise ValueError(f"connect_type must be one of {', '.join(CONNECT_TYPES)}")
        if auth_mode not in AUTH_MODES:
            raise ValueError(f"auth_mode must be one of {', '.join(AUTH_MODES)}")
        if client_mode not in CLIENT_MODES:
            raise ValueError(f"client_mode must be one of {', '.join(CLIENT_MODES)}")
        self.connect_type, self.auth_mode, self.client_mode = connect_type, auth_mode, client_mode
        self.protocol = (protocol or "tcp").lower()
        self.connect_timeout = int(connect_timeout or 10)
        self.user, self.password = db_username, db_password
        self.host, self.port = db_server_ip, int(db_port or 1521)
        if connect_type == "dsn":
            d = (dsn_override or "").strip()
            if not d or len(d) > 2000 or any(c in d for c in "\r\n\x00"):
                raise ValueError("Connect string / descriptor is empty or invalid")
            self.dsn = d
            ep = dsn_endpoints(d)
            if ep:
                self.host, self.port = ep[0]
            self.name = "descriptor" if d.startswith("(") else d
        else:
            use_sid = connect_type == "sid" or (connect_type == "auto" and bool(db_sid))
            if use_sid and not db_sid:
                raise ValueError("SID connection selected but no SID given")
            if not use_sid and not db_name:
                raise ValueError("Service name (DB Name) is required")
            self.dsn = build_descriptor(db_server_ip, self.port, service=None if use_sid else db_name,
                                        sid=db_sid if use_sid else None, protocol=self.protocol,
                                        ssl_server_dn_match=ssl_server_dn_match, wallet_location=wallet_location,
                                        timeout=self.connect_timeout)
            self.name = f"SID {db_sid}" if use_sid else db_name

    @property
    def privileged(self) -> bool:
        return self.auth_mode != "default"

    def pool_key(self) -> tuple:
        return (self.user, self.password, self.dsn, self.auth_mode)

    def endpoints(self) -> List[Tuple[str, int]]:
        return dsn_endpoints(self.dsn)

    def auth_const(self):
        return {"default": oracledb.AUTH_MODE_DEFAULT, "sysdba": oracledb.AUTH_MODE_SYSDBA,
                "sysoper": oracledb.AUTH_MODE_SYSOPER, "sysasm": oracledb.AUTH_MODE_SYSASM,
                "sysbackup": oracledb.AUTH_MODE_SYSBKP, "sysdg": oracledb.AUTH_MODE_SYSDGD,
                "syskm": oracledb.AUTH_MODE_SYSKMT}[self.auth_mode]


class OracleQueryError(Exception):
    """Raised for any Oracle connection/query failure, with a message
    that's safe to show directly to the user (never includes the
    password)."""
    pass


def _first_line(message: str) -> str:
    """
    python-oracledb error strings are two lines for most ORA-codes, e.g.:
        ORA-28000: the account is locked
        Help: https://docs.oracle.com/error-help/db/ora-28000/
    The "Help:" line is a doc link for a developer, not something useful
    in a user-facing status/error string -- keep only the first line
    wherever an Oracle error message is surfaced to the frontend. The
    full original message (Help line included) still reaches the server
    log at whichever call site logs the raw exception, so nothing is
    lost -- it's just not duplicated into what the user sees.
    """
    return message.splitlines()[0].strip() if message else message


# ── SCALABILITY (2026-08, multi-user audit) ─────────────────────────────────
# The original "connect, run one query, close" design above was a fair
# trade-off when this tab was low-frequency, per-user exploration. It no
# longer holds: Market View now polls every MARKET_VIEW_POLL_SECONDS
# (2s default) for as long as an instrument is open, bundling 5 queries
# per poll (buy/sell orders, last price, buy/sell stops) -- and multiple
# users can each be watching different instruments at the same time. A
# fresh TCP handshake + Oracle login PER QUERY under that usage pattern is
# real, avoidable overhead that scales badly with concurrent viewers,
# especially against Oracle tables that may already be heavy.
#
# Fix: one small connection pool PER DISTINCT CREDENTIAL SET (user+
# password+dsn), created lazily on first use and reused for every
# subsequent query from that same set of credentials. This keeps the
# original isolation guarantee fully intact -- two different users (or
# the same user's two different saved DB configs) NEVER share a pool or a
# connection, exactly as before -- while eliminating the repeated
# connect/login cost for the same user's own repeated polls. Pools are
# small (max 10 connections, see _get_pool's own comment for why) since
# scaling dimension this helps is NUMBER OF DISTINCT USERS, each of whom
# gets their own small pool rather than paying full connection setup cost
# on every single poll.
#
# Also replaces the per-call `with ThreadPoolExecutor(max_workers=1) as
# pool:` (created and torn down on EVERY query -- thread creation is not
# free either) with one shared, appropriately-sized executor for the
# life of the process.
_ORACLE_POOL_MAX_WORKERS = int(os.getenv("ORACLE_POOL_MAX_WORKERS", "20"))
_oracle_executor = concurrent.futures.ThreadPoolExecutor(
    max_workers=_ORACLE_POOL_MAX_WORKERS, thread_name_prefix="oracle-refdata"
)

_oracle_pools: Dict[Tuple[str, str, str], "oracledb.ConnectionPool"] = {}
# Failed logins are remembered briefly. Without this, a wrong password is retried by EVERY poll (Market View refreshes
# every few seconds), which is exactly how Oracle accounts hit ORA-28000 "locked" after FAILED_LOGIN_ATTEMPTS.
# The key contains the password, so typing a corrected password (or an explicit Test connection) retries immediately.
ORACLE_LOGIN_FAIL_COOLDOWN_S = float(os.getenv("ORACLE_LOGIN_FAIL_COOLDOWN_S", "60"))
_login_failures: Dict[tuple, Tuple[float, BaseException]] = {}


def forget_login_failure(creds: "UserOracleCredentials") -> None:
    _login_failures.pop(_pool_key(creds), None)
_oracle_pools_lock = asyncio.Lock()


def _pool_key(creds: UserOracleCredentials) -> tuple:
    return creds.pool_key()


async def _get_pool(creds: UserOracleCredentials):
    """Returns the connection pool for this exact credential set, creating
    it on first use. Guarded by a lock so two concurrent requests for a
    brand-new credential set can't each create (and leak) their own pool."""
    key = _pool_key(creds)
    pool = _oracle_pools.get(key)
    if pool is not None:
        return pool
    failed = _login_failures.get(key)
    if failed is not None:
        import time as _t
        if _t.monotonic() - failed[0] < ORACLE_LOGIN_FAIL_COOLDOWN_S:
            raise failed[1]               # same error, no new login attempt against Oracle
        _login_failures.pop(key, None)

    async with _oracle_pools_lock:
        # Re-check after acquiring the lock -- another request may have
        # already created it while this one was waiting.
        pool = _oracle_pools.get(key)
        if pool is not None:
            return pool

        loop = asyncio.get_event_loop()

        def _create():
            # BUG FIX (2026-09): max=5 was too tight for one user's own
            # legitimate concurrent usage -- get_order_book() alone can
            # fire up to 5 concurrent queries via asyncio.gather (buy,
            # sell, last price, buy stops, sell stops), and get_market_
            # summary() fires 4 MORE concurrently. If both land around the
            # same time (very likely: the frontend's auto-refresh timer
            # calls refreshMarketSummary() and loadOrderBook() together
            # every poll), that's up to 9 concurrent queries competing for
            # only 5 pooled connections -- the rest simply queue and wait
            # (POOL_GETMODE_WAIT blocks rather than failing), which is
            # very plausibly why the order book itself felt slow/needed a
            # retry: its own queries were stuck waiting behind the
            # summary's slower COUNT(*) queries for a free connection.
            # Raised to comfortably cover one user's own worst-case burst.
            return oracledb.create_pool(
                user=creds.user, password=creds.password, dsn=creds.dsn,
                min=1, max=10, increment=1,
                getmode=oracledb.POOL_GETMODE_TIMEDWAIT,
                wait_timeout=5000,          # ms: fail fast with a clear error instead of queueing forever on a saturated pool
                ping_interval=60,           # drop dead connections after a DB / firewall restart instead of failing a query
            )

        try:
            pool = await loop.run_in_executor(_oracle_executor, _create)
        except Exception as e:
            import time as _t
            if len(_login_failures) > 256:
                _login_failures.clear()
            _login_failures[key] = (_t.monotonic(), e)
            raise
        _oracle_pools[key] = pool
        return pool


# ---- exact numbers -----------------------------------------------------------------------------------------------------------
# Oracle NUMBER holds up to 38 digits. Without a type handler the driver hands some NUMBER columns back as Python floats, and a double
# keeps only ~15-16 digits: 999999999999999999 became 1000000000000000000. Every NUMBER is fetched as an exact Decimal and turned into
# an int when it has no fraction (floats only for real decimals such as prices, as before).
_JS_SAFE = 2 ** 53 - 1


def _exact_num(d):
    if d is None:
        return None
    try:
        i = int(d)
    except (ValueError, OverflowError, decimal.InvalidOperation):
        return float(d)
    return i if d == i else float(d)


def _exact_number_handler(cursor, metadata):
    if metadata.type_code is oracledb.DB_TYPE_NUMBER:
        return cursor.var(decimal.Decimal, arraysize=cursor.arraysize, outconverter=_exact_num)
    return None


def wire_int(v):
    """JSON numbers are doubles in the browser: an integer above 2**53-1 would be rounded there, so it travels as a string."""
    if isinstance(v, int) and not isinstance(v, bool) and abs(v) > _JS_SAFE:
        return str(v)
    return v


async def _execute_query(creds: UserOracleCredentials, sql: str,
                          params: Optional[dict] = None,
                          arraysize: Optional[int] = None,
                          transform=None, info: Optional[dict] = None, exact_numbers: bool = True,
                          timeout_ms: Optional[int] = None) -> List[tuple]:
    """
    Runs `sql` against a connection acquired from this credential set's
    pool (see _get_pool above), returning it to the pool afterward rather
    than closing it outright. No cross-user/cross-credential sharing --
    still the single choke point every query method below goes through.
    """
    import fake_oracle                      # FAKE_ORACLE=1 only: a simulated database for trying the app without Oracle
    if fake_oracle.ENABLED:
        try:
            rows = fake_oracle.run(sql, params, info)
            return transform(rows) if transform is not None else rows
        except Exception as e:
            raise OracleQueryError(str(e)) from e
    if oracledb is None:
        raise OracleQueryError("python-oracledb not installed on the server")
    mode = ensure_oracle_client()
    if mode == "none":
        raise OracleQueryError(
            "Oracle Instant Client (Thick mode) could not be initialized on the server and ORACLE_CLIENT_MODE=thick "
            "forbids the Thin fallback -- check ORACLE_INSTANT_CLIENT_DIR / that the client libs are in the container")
    if creds.client_mode == "thick" and mode != "thick":
        raise OracleQueryError("This configuration requires Thick mode, but this backend runs in Thin mode "
                               f"({_client_note or 'Instant Client not available'})")

    # BUG FIX (2026-09): `pool = await _get_pool(creds)` used to sit OUTSIDE
    # this try/except, below. _get_pool()'s _create() is where the actual
    # Oracle LOGIN happens (oracledb.create_pool() connects and
    # authenticates immediately, it doesn't defer that to first acquire())
    # -- so any login-time failure (wrong password, ORA-28000 account
    # locked, ORA-12154 bad DSN, listener unreachable, etc.) raised a raw,
    # unwrapped oracledb.exceptions.DatabaseError straight out of
    # _execute_query instead of the OracleQueryError every caller of this
    # function is written to expect. Concretely: test_connection() below
    # only catches OracleQueryError, so a locked account blew straight
    # through it as an unhandled exception; main.py's test_db_connection
    # endpoint has no try/except of its own around that call at all, so
    # the user saw a bare 500 Internal Server Error / stack trace instead
    # of the normal {"status": "oracle_error", "detail": "..."} response
    # every OTHER connection problem (timeout, refused, DNS) already
    # returns gracefully. Every other _execute_query call site (search_
    # instruments, get_market_summary, etc.) had the same gap -- a locked/
    # bad account on a user's FIRST query of the session (when the pool
    # doesn't exist yet) would 500 instead of surfacing as the normal
    # "Oracle query failed: ..." 502 those endpoints already handle for
    # every later query on that same (now-cached) pool. Moving pool
    # acquisition inside the try below closes that gap everywhere at once.
    def _blocking():
        if creds.privileged:
            # SYSDBA / SYSOPER / SYSASM logins cannot come from a pool: one standalone connection per query
            conn = oracledb.connect(user=creds.user, password=creds.password, dsn=creds.dsn, mode=creds.auth_const())
        else:
            conn = pool.acquire()
        try:
            if info is not None:
                info["version"] = conn.version
            if timeout_ms:
                conn.call_timeout = int(timeout_ms)        # a round trip that takes longer is cancelled by the driver (DPY-4024 / ORA-03156)
            cur = conn.cursor()
            if exact_numbers and oracledb is not None:
                cur.outputtypehandler = _exact_number_handler
            if arraysize:
                cur.arraysize = arraysize
                cur.prefetchrows = arraysize + 1      # first round trip already carries a full batch
            cur.execute(sql, params or {})
            if info is not None and cur.description:
                info["columns"] = [d[0] for d in cur.description]
            rows = cur.fetchall()
            # optional post-processing runs HERE, in the worker thread, not on the event loop
            return transform(rows) if transform is not None else rows
        finally:
            if timeout_ms:
                try:
                    conn.call_timeout = 0                  # pooled: the next borrower must not inherit this limit
                except Exception:
                    pass
            conn.close()  # returns the connection to the POOL, does not disconnect

    try:
        pool = None if creds.privileged else await _get_pool(creds)
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_oracle_executor, _blocking)
    except Exception as e:
        # Never let a raw exception (which could theoretically echo
        # back parts of the DSN/credentials in some driver error
        # strings) propagate unfiltered -- wrap it in our own message.
        raise OracleQueryError(str(e)) from e


_HINTS = (
    ("ORA-28009", "Connections as SYS/SYSTEM-level privileged accounts need the matching login mode: set Login mode to SYSDBA (SYS) in this configuration."),
    ("ORA-12514", "The listener does not know that service name. Check DB Name / Service Name (lsnrctl services on the DB host), or choose 'SID' if the database is only registered by SID."),
    ("ORA-12505", "The listener does not know that SID. Check the SID (v$instance.instance_name) or use the service name instead."),
    ("ORA-12541", "Nothing is listening on that host/port. Check the port (default 1521) and that the listener is running."),
    ("ORA-12154", "The connect identifier could not be resolved. Check the connect string / TNS alias (and TNS_ADMIN when using tnsnames.ora)."),
    ("ORA-01017", "Wrong username or password (or, on 11g, a case-sensitive password mismatch)."),
    ("ORA-28000", "The account is locked: unlock it on the database (ALTER USER ... ACCOUNT UNLOCK)."),
    ("ORA-28001", "The password has expired: change it on the database, then update it here."),
    ("ORA-28040", "No matching authentication protocol: the server only allows an old/new password verifier the driver lacks. Try Thick mode, or check SQLNET.ALLOWED_LOGON_VERSION_SERVER."),
    ("ORA-12170", "Connect timed out. A firewall may be dropping the traffic, or the host is unreachable from this server."),
    ("ORA-12537", "The listener closed the connection (TNS connection closed): check the listener's valid-node checking / firewall."),
    ("DPY-3010", "This database is older than 12.1, which Thin mode cannot reach: Thick mode (Oracle Instant Client 19.x) is needed."),
    ("DPY-3015", "The server only offers an old password verifier that Thin mode cannot use. Use Thick mode or reset the password on a 12c+ verifier."),
    ("DPY-4027", "This connect string form is not accepted here: use the Service/SID fields or a full (DESCRIPTION=...) descriptor."),
    ("DPY-6005", "Could not connect: check host, port and that the listener is reachable from this server."),
    ("DPI-1047", "Oracle Client libraries could not be loaded: the Instant Client is missing or not 64-bit compatible in this container."),
    ("DPI-1050", "The Oracle Client is too old for this server. Use Instant Client 19.x for Oracle 11.2 or 12.x."),
    ("DPY-3001", "This feature needs Thick mode (native network encryption / external auth). Use Thick mode."),
)


def _hint(detail: str) -> str:
    for code, text in _HINTS:
        if code in detail:
            if code == "DPY-3010" and _client_mode != "thick":
                text += f" This backend runs in Thin mode: {_client_note or 'no Oracle Instant Client is loaded'}."
            return text
    return ""


async def test_connection(creds: UserOracleCredentials) -> dict:
    """Connectivity probe: TCP first (fast, cheap), then a real Oracle login that also reports what it reached
    (server version, service, instance, which driver mode was used). Returns a dict with status/detail, never raises."""
    if not creds.dsn or not creds.user:
        return {"status": "no_config", "detail": "No database configuration saved yet"}
    forget_login_failure(creds)                  # an explicit Test is the user asking for a fresh attempt

    import fake_oracle
    eps = [] if fake_oracle.ENABLED else creds.endpoints()      # nothing to probe on the network for the simulated database
    first_fail = None
    reachable = not eps                          # a bare tnsnames alias cannot be pre-checked
    for host, port in eps:
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=5.0)
            writer.close()
            await writer.wait_closed()
            reachable = True
            break
        except asyncio.TimeoutError:
            first_fail = first_fail or {"status": "timeout", "detail": f"No response from {host}:{port} within 5s"}
        except ConnectionRefusedError:
            first_fail = first_fail or {"status": "refused", "detail": f"{host}:{port} refused the connection"}
        except OSError as e:
            first_fail = first_fail or {"status": "dns_error" if "Name or service" in str(e) else "error", "detail": str(e)}
    if not reachable:
        return first_fail

    info: dict = {}
    try:
        rows = await _execute_query(
            creds,
            "SELECT SYS_CONTEXT('USERENV','SESSION_USER'), SYS_CONTEXT('USERENV','SERVICE_NAME'), "
            "SYS_CONTEXT('USERENV','INSTANCE_NAME'), SYS_CONTEXT('USERENV','DB_NAME') FROM DUAL", info=info)
        who, svc, inst, dbn = (rows[0] + (None,) * 4)[:4] if rows else (None,) * 4
        ci = client_info()
        ver = info.get("version") or "?"
        detail = (f"Connected as {who or creds.user}{' (' + creds.auth_mode.upper() + ')' if creds.privileged else ''} to Oracle {ver}"
                  f" [{creds.name}; service {svc or '-'}, instance {inst or '-'}, db {dbn or '-'}]"
                  f" via {ci['driver_mode']} mode" + (f" {ci['client_version']}" if ci['client_version'] else ""))
        return {"status": "ok", "detail": detail, "server_version": ver, "driver_mode": ci["driver_mode"],
                "client_version": ci["client_version"], "service": svc, "instance": inst, "session_user": who}
    except OracleQueryError as e:
        detail = _first_line(str(e))
        status = "timeout" if "timed out" in detail.lower() else "oracle_error"
        hint = _hint(str(e))
        return {"status": status, "detail": detail + (f"  -> {hint}" if hint else ""), "hint": hint}


# ============================================================================
# Reference-data queries -- every one takes `creds` explicitly, scoping the
# query to whichever user made the request. Nothing is cached.
# ============================================================================

async def search_instruments(creds: UserOracleCredentials, query: str = "", limit: int = 5000) -> List[Dict]:
    """NSC_TVALREF -> CVAL, SINTEPB (min price), SINTEPH (max price),
    QMAXAC (max qty buy), QMAXVT (max qty sell). `query` filters CVAL via
    LIKE if given; empty query returns everything (up to `limit`, 0 = no cap)."""
    q = (query or "").strip().upper()
    if q:
        sql = ("SELECT CVAL, SINTEPB, SINTEPH, QMAXAC, QMAXVT FROM NSC_TVALREF "
               "WHERE UPPER(CVAL) LIKE :pattern")
        params = {"pattern": f"%{q}%"}
    else:
        sql = "SELECT CVAL, SINTEPB, SINTEPH, QMAXAC, QMAXVT FROM NSC_TVALREF"
        params = {}
    if limit and limit > 0:
        sql = f"SELECT * FROM ({sql}) WHERE ROWNUM <= {int(limit)}"

    rows = await _execute_query(creds, sql, params)
    return [
        {
            "isin": str(cval).strip(),
            "min_price": float(sintepb) if sintepb is not None else None,
            "max_price": float(sinteph) if sinteph is not None else None,
            "max_qty_buy": wire_int(int(qmaxac)) if qmaxac is not None else None,
            "max_qty_sell": wire_int(int(qmaxvt)) if qmaxvt is not None else None,
        }
        for cval, sintepb, sinteph, qmaxac, qmaxvt in rows
    ]


async def search_brokers(creds: UserOracleCredentials, query: str = "", limit: int = 5000) -> List[str]:
    """NSC_TCCBROKER -> CIDADC only."""
    q = (query or "").strip().upper()
    if q:
        sql = "SELECT CIDADC FROM NSC_TCCBROKER WHERE UPPER(CIDADC) LIKE :pattern"
        params = {"pattern": f"%{q}%"}
    else:
        sql = "SELECT CIDADC FROM NSC_TCCBROKER"
        params = {}
    if limit and limit > 0:
        sql = f"SELECT * FROM ({sql}) WHERE ROWNUM <= {int(limit)}"

    rows = await _execute_query(creds, sql, params)
    return [str(r[0]).strip() for r in rows]


async def search_positions(creds: UserOracleCredentials, query: str = "", limit: int = 20) -> List[Dict]:
    """
    item 10 (2026-09): lightweight type-ahead search over NSC_TCCPOSITIONS,
    same pattern as search_instruments() -- matches `query` against EITHER
    CISIN (instrument) or NCPTEOMSB (account) via LIKE, empty query returns
    nothing (unlike search_instruments, this table can be very large, so a
    truly unfiltered browse stays on query_positions()'s existing raw-WHERE
    path instead of this endpoint). Meant to power a debounced search box
    identical to Market View's instrument search, not the full unified
    query the Positions & Accounts panel already had.
    """
    q = (query or "").strip().upper()
    if not q:
        return []
    sql = ("SELECT CISIN, NCPTEOMSB, CIDADC, SHORTSELLPOS, OWNERSHIPPOS "
           "FROM NSC_TCCPOSITIONS "
           "WHERE UPPER(CISIN) LIKE :pattern OR UPPER(NCPTEOMSB) LIKE :pattern")
    params = {"pattern": f"%{q}%"}
    if limit and limit > 0:
        sql = f"SELECT * FROM ({sql}) WHERE ROWNUM <= {int(limit)}"

    rows = await _execute_query(creds, sql, params)
    return [
        {
            "cisin": str(cisin).strip(),
            "account": str(ncpteomsb).strip(),
            "broker": str(cidadc).strip(),
            "short_sell_pos": str(int(shortsellpos)) if shortsellpos is not None else "0",
            "ownership_pos": str(int(ownershippos)) if ownershippos is not None else "0",
            "available_qty": str(int(ownershippos or 0) - int(shortsellpos or 0)),
            "eligible_for_sell": (int(ownershippos or 0) > int(shortsellpos or 0)),
        }
        for cisin, ncpteomsb, cidadc, shortsellpos, ownershippos in rows
    ]


POSITIONS_MAX_LIMIT = int(os.getenv("POSITIONS_MAX_LIMIT", "500000"))


async def query_positions(creds: UserOracleCredentials, where_clause: str = "", limit: int = 0, columnar: bool = False,
                          filter_def: Optional[dict] = None) -> Dict:
    """
    Free-form query against NSC_TCCPOSITIONS. Returns candidate accounts
    for buy/sell/cross alike -- no ownership/eligibility filtering happens
    here; the caller's own WHERE clause already selects exactly the
    clients they want.

    `limit <= 0` means NO cap -- the entire matching result set is fetched.
    `total_matching` is computed via COUNT(*) OVER () in the SAME query
    execution as the fetched rows, so it's guaranteed internally
    consistent -- any difference from a manual count run separately is
    purely because this is a live, constantly-updating table.
    """
    if filter_def:
        # the Visual Query Builder's structured filter (no typed SQL at all): validated against the five known columns, values bound
        import query_builder as _qb
        clause, binds = _qb.build_filter(filter_def, _qb.Scope({"NSC_TCCPOSITIONS": _qb.POSITIONS_TABLE}, _qb.PROFILES["positions"]))
    else:
        clause, binds = parse_positions_filter(where_clause)
    # Never uncapped (tools-usage review #6): limit <= 0 now means "the configured ceiling", not "everything".
    limit = min(int(limit), POSITIONS_MAX_LIMIT) if limit and limit > 0 else POSITIONS_MAX_LIMIT

    # No COUNT(*) OVER (): the analytic count made Oracle produce the whole match before the first row. The exact
    # total is only needed when the cap was hit, and then it is one cheap COUNT(*) below.
    sql = "SELECT CISIN, NCPTEOMSB, CIDADC, SHORTSELLPOS, OWNERSHIPPOS FROM NSC_TCCPOSITIONS"
    if clause and limit and limit > 0:
        sql += f" WHERE ({clause}) AND ROWNUM <= {int(limit)}"
    elif clause:
        sql += f" WHERE {clause}"
    elif limit and limit > 0:
        sql += f" WHERE ROWNUM <= {int(limit)}"

    logger.info(f"Positions query executing (dsn={creds.dsn}): {sql}")
    def _shape_rows(rows):
        # columnar=True (the browser's format): [cisin, account, broker, short_sell_pos, ownership_pos] per row -- no repeated key
        # names, so half the JSON, parsed faster. available_qty / eligible_for_sell are derived by the reader (ownership - short).
        out = []
        ap = out.append
        for cisin, ncpteomsb, cidadc, shortsellpos, ownershippos in rows:
            # the two quantities travel as STRINGS: they can exceed 2**53 and the browser would round them
            ap([str(cisin).strip(), str(ncpteomsb).strip(), str(cidadc).strip(),
                str(int(shortsellpos)) if shortsellpos is not None else "0", str(int(ownershippos)) if ownershippos is not None else "0"])
        return out

    def _shape(rows):
        if columnar:
            return _shape_rows(rows)
        # one pass, in the worker thread; ints are already ints for NUMBER columns, only None needs care
        out = []
        ap = out.append
        for cisin, ncpteomsb, cidadc, shortsellpos, ownershippos in rows:
            ss = int(shortsellpos) if shortsellpos is not None else 0
            ow = int(ownershippos) if ownershippos is not None else 0
            ap({"cisin": str(cisin).strip(), "account": str(ncpteomsb).strip(), "broker": str(cidadc).strip(),
                "short_sell_pos": str(ss), "ownership_pos": str(ow), "available_qty": str(ow - ss), "eligible_for_sell": ow > ss})
        return out

    result = await _execute_query(creds, sql, params=binds or None, arraysize=5000, transform=_shape)
    total_matching = len(result)
    capped = len(result) >= limit
    if capped:
        try:
            cnt_sql = "SELECT COUNT(*) FROM NSC_TCCPOSITIONS" + (f" WHERE {clause}" if clause else "")
            total_matching = int((await _execute_query(creds, cnt_sql, params=binds or None))[0][0])
        except Exception as e:
            logger.warning(f"positions total count failed (non-critical): {e}")
    logger.info(
        f"Positions query: fetched {len(result)} row(s), Oracle reports "
        f"{total_matching} total matching (where={clause!r}, limit={limit})"
    )

    if len(result) == 0:
        try:
            # visibility check only: ROWNUM <= 1 stops at the first row instead of counting a table of millions on every empty result
            count_rows = await _execute_query(creds, "SELECT COUNT(*) FROM NSC_TCCPOSITIONS WHERE ROWNUM <= 1")
            seen = bool(count_rows and count_rows[0][0])
            logger.info(f"Diagnostic: NSC_TCCPOSITIONS {'has rows' if seen else 'is EMPTY or not readable'} for this user's DB account")
        except Exception as e:
            logger.warning(f"Diagnostic COUNT(*) also failed: {e}")

    return {"rows": result, "total_matching": total_matching, "capped": capped}


async def get_instrument(creds: UserOracleCredentials, cval_isin: str) -> Optional[Dict]:
    """Single-instrument lookup, live (no cache)."""
    rows = await _execute_query(
        creds,
        "SELECT CVAL, SINTEPB, SINTEPH, QMAXAC, QMAXVT FROM NSC_TVALREF WHERE CVAL = :isin",
        {"isin": cval_isin},
    )
    if not rows:
        return None
    cval, sintepb, sinteph, qmaxac, qmaxvt = rows[0]
    return {
        "isin": str(cval).strip(),
        "min_price": float(sintepb) if sintepb is not None else None,
        "max_price": float(sinteph) if sinteph is not None else None,
        "max_qty_buy": int(qmaxac) if qmaxac is not None else None,
        "max_qty_sell": int(qmaxvt) if qmaxvt is not None else None,
    }


async def search_accounts(creds: UserOracleCredentials, query: str = "", limit: int = 1000) -> List[str]:
    """NSC_TCCINVESTACCT -> NCPTEOMSB only. Kept as a fallback source for
    generate_orders() when the frontend didn't supply its own
    accounts_pool from the Positions & Accounts query."""
    q = (query or "").strip().upper()
    if q:
        sql = "SELECT NCPTEOMSB FROM NSC_TCCINVESTACCT WHERE UPPER(NCPTEOMSB) LIKE :pattern"
        params = {"pattern": f"%{q}%"}
    else:
        sql = "SELECT NCPTEOMSB FROM NSC_TCCINVESTACCT"
        params = {}
    if limit and limit > 0:
        # without a search, a random sample of the accounts (Oracle keeps only the top `limit` while sorting): ROWNUM alone returned the
        # first rows in storage order, a block of neighbouring accounts, so generated orders kept going to the same few brokers' clients
        inner = f"{sql} ORDER BY DBMS_RANDOM.VALUE" if not q else sql
        sql = f"SELECT * FROM ({inner}) WHERE ROWNUM <= {int(limit)}"
    rows = await _execute_query(creds, sql, params)
    return [str(r[0]).strip() for r in rows]


# ============================================================================
# Market View (2026-07 addition) -- buy/sell/trade counts + a simple order
# book, same per-credential/ephemeral-connection pattern as everything
# above: opens a connection with the calling user's own active DB config,
# runs the query, closes it. No caching here (caching, if any, happens at
# the main.py layer with an explicit short TTL, since you said a few
# seconds of staleness is fine but this module itself stays "always
# live, no shared state" like the rest of the file).
# ============================================================================

async def get_market_summary(creds: UserOracleCredentials) -> Dict:
    """Buy order count, sell order count, trade count, stop order count.
    Table names only (NSC_TOMA/NSC_TOMV/NSC_TTRAN/NSC_TOCD) -- no
    column-name risk, just COUNT(*).

    PERFORMANCE (2026-09): confirmed these tables can hold millions of
    rows (5-6M+ each, per real screenshots) -- a bare COUNT(*) with no
    WHERE clause forces a full table/index scan on Oracle (there's no
    free approximate-count the way some other databases offer), so each
    one of these can genuinely take seconds on a table that size, and
    Oracle load scales with how heavy these tables actually are, not
    with anything this code controls. Two fixes:
      1. Run all 4 concurrently (asyncio.gather) instead of one after
         another -- cuts wall-clock time from the SUM of all 4 counts to
         roughly the SLOWEST single one.
      2. This function's own result gets a LONGER, separate cache TTL
         than the per-instrument order book (see MARKET_VIEW_SUMMARY_
         POLL_SECONDS in main.py) -- these aggregate counts don't need
         to be re-queried every single poll cycle to still feel "live";
         giving Oracle breathing room here directly reduces load, and
         stops slow queries from piling up faster than they complete.
    If even this isn't fast enough in practice, the real fix is querying
    Oracle's last-gathered optimizer statistics (NUM_ROWS in ALL_TABLES/
    USER_TABLES) instead of a live COUNT(*) -- that's a metadata lookup,
    not a table scan, but it's only as fresh as the last stats-gathering
    job (commonly nightly), so it trades live-accuracy for speed. Worth
    doing if these counts still feel too slow after this fix.
    """
    buy_task = _execute_query(creds, "SELECT COUNT(*) FROM NSC_TOMA")
    sell_task = _execute_query(creds, "SELECT COUNT(*) FROM NSC_TOMV")
    trade_task = _execute_query(creds, "SELECT COUNT(*) FROM NSC_TTRAN")
    stop_task = _execute_query(creds, "SELECT COUNT(*) FROM NSC_TOCD")
    buy_rows, sell_rows, trade_rows, stop_rows = await asyncio.gather(
        buy_task, sell_task, trade_task, stop_task
    )
    return {
        "buy_count": buy_rows[0][0] if buy_rows else 0,
        "sell_count": sell_rows[0][0] if sell_rows else 0,
        "trade_count": trade_rows[0][0] if trade_rows else 0,
        "stop_order_count": stop_rows[0][0] if stop_rows else 0,
    }


async def get_current_price(creds: UserOracleCredentials, isin: str) -> Optional[float]:
    """
    item 9 (2026-09): the SOLE real-time price for an instrument, straight
    from NSC_TVALDYN.PAVTDRCOTVAL for the row matching CVAL = :isin --
    per explicit request, this REPLACES both the earlier PDRCOTVAL-based
    "last traded price" row AND the client-side bid/ask midpoint estimate
    that used to sit alongside it in the Market View panel. There is now
    exactly one price shown for an instrument, and it always comes from
    this query -- nothing about it is computed in the browser.
    Same "always live, no shared state" pattern as the rest of this file.
    """
    rows = await _execute_query(
        creds,
        "SELECT PAVTDRCOTVAL FROM NSC_TVALDYN WHERE CVAL = :isin",
        {"isin": isin},
    )
    if not rows or rows[0][0] is None:
        return None
    return float(rows[0][0])


# Old name kept as an alias -- get_order_book() below (and anywhere else
# already calling get_last_traded_price) keeps working unchanged; only the
# underlying column/semantics changed (PDRCOTVAL -> PAVTDRCOTVAL).
get_last_traded_price = get_current_price


async def get_stop_orders(creds: UserOracleCredentials, isin: str, limit: int = 100) -> Dict:
    """
    item 8 (2026-08): resting stop orders for an instrument, from NSC_TOCD.

    Column names confirmed from your NSC_TOCD schema screenshot: ISENSOM
    (side, A/V -- same convention as NSC_TOMA/NSC_TOMV), CVAL (instrument),
    IMAJOM (order update status -- same 'X' = fully executed/removed
    convention confirmed for NSC_TOMA/NSC_TOMV, so the same exclusion
    filter applies here: a stop that has triggered and matched is gone
    from NSC_TOCD's perspective and must not be shown as still resting),
    PDCHOM (trigger price of order -- this IS the economically relevant
    number for a still-resting stop, since POMSAI/the order's own limit
    price may be blank for a pure stop-loss that becomes a market order
    on trigger), QTOT (total quantity), NCPTEOMSB (client account number,
    same column as NSC_TOMA/NSC_TOMV).

    Deliberately does NOT try to simulate whether a given stop is "about
    to trigger" against the live last-traded price -- that's the
    exchange's matching engine's job, not something this monitoring app
    should second-guess. It only reports what NSC_TOCD says is currently
    resting (IMAJOM != 'X'), which is the same honest, minimal-assumption
    approach taken for the main order book's IMAJOM filter.
    """
    limit = max(1, min(int(limit), 1000))
    # BUG FIX (2026-08): RTRIM(IMAJOM) != 'X' looked right but is a classic
    # Oracle gotcha -- Oracle treats an empty string as NULL. RTRIM(' ')
    # produces '' (empty), which Oracle silently coerces to NULL, and
    # `NULL != 'X'` evaluates to NULL (neither TRUE nor FALSE) -- which a
    # WHERE clause treats as FALSE, excluding the row. Since blank IMAJOM
    # (a single space, not literally NULL) is almost certainly what MOST
    # still-resting orders actually have, this silently excluded nearly
    # everything, which is exactly the "no order book returned" symptom.
    # LIKE-based prefix matching sidesteps this entirely: `IMAJOM NOT LIKE
    # 'X%'` never produces NULL from a non-null column (LIKE only returns
    # NULL if an operand itself is NULL, which the first branch already
    # handles), and 'X%' still correctly matches 'X' whether or not it's
    # padded with trailing spaces -- so this is BOTH correct (unlike the
    # RTRIM version) and still implements the confirmed rule (exclude only
    # IMAJOM='X', not the narrower "M or blank" allowlist this replaced).
    IMAJOM_FILTER = "(IMAJOM IS NULL OR IMAJOM NOT LIKE 'X%')"

    async def _fetch_side(side_code: str) -> List[Dict]:
        rows = await _execute_query(
            creds,
            f"SELECT * FROM (SELECT CVAL, PDCHOM, QTOT, NCPTEOMSB, ROWIDTOCHAR(ROWID) FROM NSC_TOCD "
            f"WHERE CVAL = :isin AND ISENSOM = :side AND {IMAJOM_FILTER} "
            f"ORDER BY PDCHOM ASC, IPRI ASC) WHERE ROWNUM <= {limit}",
            {"isin": isin, "side": side_code},
        )
        out = []
        for r in rows:
            out.append({
                "isin": str(r[0]).strip(),
                "price": float(r[1]) if r[1] is not None else None,  # trigger price (PDCHOM)
                "quantity": wire_int(r[2]),
                "client": (str(r[3]).strip() if r[3] is not None else None),
                "is_stop": True,
                "rid": (str(r[4]) if len(r) > 4 and r[4] is not None else None),
                "table": "NSC_TOCD",
            })
        return out

    buy_stops = await _fetch_side("A")
    sell_stops = await _fetch_side("V")
    return {"isin": isin, "buy_stop_orders": buy_stops, "sell_stop_orders": sell_stops}


async def get_order_book(creds: UserOracleCredentials, isin: str, buy_limit: int = 20, sell_limit: int = 20, include_stops: bool = True) -> Dict:
    """
    Top buy and sell orders for one instrument.

    item 3 (2026-08): buy_limit/sell_limit are now independent (used to be
    one shared `limit`) so a "Load 100 more" click on just the buy side
    doesn't also re-fetch/resize the sell side.

    item 7/8 (2026-08): also returns the current price
    (NSC_TVALDYN.PAVTDRCOTVAL, see get_last_traded_price) and resting stop orders (NSC_TOCD) in the SAME
    call, since the frontend already polls this function every 5s for the
    selected instrument -- bundling these in avoids adding two more
    separate round-trips to Oracle per poll. include_stops=False lets a
    "load more" call (which only needs to re-fetch ONE side's regular
    orders) skip the extra stop-order query and last-price lookup, since
    those are unrelated to how many buy/sell rows are shown.

    Column names confirmed from your NSC_TOMA/NSC_TOMV schema screenshots
    (2026-08) -- the earlier placeholder guessed "CISIN"/"PRICE"/
    "QUANTITY", which don't exist on these tables at all (that's exactly
    what caused ORA-00904). The real columns:
      - CVAL     = instrument ID (NOT CISIN -- CISIN is specific to
                   NSC_TCCPOSITIONS, a different table with a different
                   column name for the same concept)
      - POMSAI   = price entered for the order
      - QTOT     = total quantity of the order

    CLIENT COLUMN (2026-08 addition, item 2 -- Market View "who placed
    this order" column): NSC_TCCPOSITIONS already confirmed an account
    column named NCPTEOMSB (found via a direct `SELECT * FROM
    NSC_TCCPOSITIONS WHERE ROWNUM <= 5` against the live schema). NSC_TOMA/
    NSC_TOMV are NOT confirmed to carry the same column name -- this is a
    guess following the same naming convention used elsewhere in this
    schema, NOT a verified column. To stay safe, the 4-column query is
    tried FIRST; if Oracle rejects it with ORA-00904 (column doesn't
    exist under that name on this table), this transparently falls back
    to the original 3-column query with client=None, so a wrong guess
    degrades gracefully instead of breaking the whole tab. If you want to
    verify/fix the real column name, run `SELECT * FROM NSC_TOMA WHERE
    ROWNUM <= 5` directly against Oracle (any client -- SQL*Plus, a
    notebook, oracledb directly) and update CLIENT_COL below.
    """
    buy_limit = max(1, min(int(buy_limit), 1000))
    sell_limit = max(1, min(int(sell_limit), 1000))
    CLIENT_COL = "NCPTEOMSB"

    # BUG FIX (2026-08, item 7 -- confirmed business rule): previously this
    # used an INCLUSION allowlist -- only IMAJOM = 'M' or blank was shown,
    # everything else (including 'X') was hidden -- based on an unconfirmed
    # guess about which values mean "still live". That guess risked hiding
    # genuinely-active orders that happen to carry some OTHER live-state
    # code this schema uses, which was never actually verified.
    #
    # Now confirmed directly: IMAJOM = 'X' specifically means the order has
    # been fully executed/filled/traded -- it's done, and belongs off the
    # book. Nothing else about IMAJOM's other values is confirmed one way
    # or the other, so the correct, minimal rule is an EXCLUSION rule: hide
    # only rows we KNOW are finished (IMAJOM = 'X'), and show everything
    # else, rather than hiding everything we're not sure is still live.
    #
    # BUG FIX, take 2 (2026-08): the first attempt used `RTRIM(IMAJOM) !=
    # 'X'`, which is a classic Oracle gotcha -- Oracle treats an empty
    # string as NULL. RTRIM(' ') produces '' (empty), Oracle silently
    # coerces that to NULL, and `NULL != 'X'` evaluates to NULL (neither
    # TRUE nor FALSE) -- a WHERE clause treats that as FALSE, excluding
    # the row. Since blank IMAJOM (a single space, not literally NULL) is
    # almost certainly what MOST still-resting orders actually have, this
    # silently excluded nearly everything -- exactly the "no order book
    # returned at all" symptom. LIKE-based prefix matching sidesteps this
    # entirely: `IMAJOM NOT LIKE 'X%'` never produces NULL from a non-null
    # column (LIKE only returns NULL if an operand itself is NULL, which
    # the first branch already handles), and 'X%' still correctly matches
    # 'X' whether or not it's padded with trailing spaces -- so this is
    # BOTH correct (unlike the RTRIM version) AND still implements the
    # confirmed exclude-only-X rule (not the narrower "M or blank"
    # allowlist this replaced).
    IMAJOM_FILTER = "(IMAJOM IS NULL OR IMAJOM NOT LIKE 'X%')"

    # BUG FIX (2026-09): buy/sell queries used to sort the ENTIRE table by
    # raw price (DESC for buy, ASC for sell) with no price bound at all --
    # "top N by price" picked whatever rows had the most EXTREME price
    # values anywhere in the table, with no relationship to the actual
    # market. In a test/simulator environment where old, never-cancelled
    # orders from earlier test runs can sit in these tables indefinitely
    # (IMAJOM only excludes fully-executed ones, not stale-but-still-
    # "resting" ones), a single leftover order at an unrealistic price
    # would dominate the top of the book, making the whole displayed
    # depth look unrelated to the real last-traded price -- exactly the
    # reported symptom. The correct order book construction bounds
    # candidate rows to a reasonable band AROUND the actual last-traded
    # price first, THEN takes the best (closest-to-spread) rows within
    # that band -- so stale extreme-price noise outside the band is
    # excluded entirely, rather than being sorted to the very top of the
    # results. PRICE_BAND_PCT is the width of that band on each side of
    # last_price; if there's no last_price yet (no trades ever recorded
    # for this instrument), there's no reference point to bound against,
    # so this falls back to the previous unbounded behavior for that case
    # only -- with no trade history, "around the last trade" isn't a
    # well-defined constraint yet.
    PRICE_BAND_PCT = 0.20  # -20% around last_price

    # last_price is needed to bound the buy/sell queries below, so it's
    # fetched FIRST (not concurrently with them, unlike stop orders which
    # are independent of it) -- one extra sequential round-trip, but
    # required for correctness now that the book is anchored to it.
    try:
        last_price = await get_last_traded_price(creds, isin)
    except Exception as e:
        logger.warning(f"get_order_book: last-price lookup failed for {isin} (non-critical): {e}")
        last_price = None

    if last_price is not None and last_price > 0:
        price_lo = last_price * (1 - PRICE_BAND_PCT)
        price_hi = last_price * (1 + PRICE_BAND_PCT)
        price_bound_sql = " AND POMSAI BETWEEN :price_lo AND :price_hi "
        price_bound_params = {"price_lo": price_lo, "price_hi": price_hi}
    else:
        # No trade history for this instrument yet -- no reference point
        # to bound against, fall back to the previous unbounded top-N.
        price_bound_sql = ""
        price_bound_params = {}

    async def _fetch(table: str, order_dir: str, row_limit: int) -> tuple:
        """Returns (rows, has_client, has_traded). Each row: CVAL, POMSAI, QTOT, [client], [QNGOM], ROWID. The client column and
        QNGOM (quantity already traded) are asked for first; a database without one of them (ORA-00904) gets the query without it."""
        params = {"isin": isin, **price_bound_params}
        last_err = None
        for client, traded in ((True, True), (True, False), (False, True), (False, False)):
            cols = "CVAL, POMSAI, QTOT" + (f", {CLIENT_COL}" if client else "") + (", QNGOM" if traded else "")
            try:
                rows = await _execute_query(
                    creds,
                    f"SELECT * FROM (SELECT {cols}, ROWIDTOCHAR(ROWID) FROM {table} "
                    f"WHERE CVAL = :isin AND {IMAJOM_FILTER} {price_bound_sql} "
                    f"ORDER BY POMSAI {order_dir} NULLS LAST, IPRI ASC) WHERE ROWNUM <= {row_limit}",
                    params,
                )
                return rows, client, traded
            except OracleQueryError as e:
                if "ORA-00904" not in str(e):
                    raise
                last_err = e
        raise last_err

    def _to_rows(rows, has_client, has_traded, table) -> List[Dict]:
        out = []
        for r in rows:
            row = {
                "isin": str(r[0]).strip(),
                "price": float(r[1]) if r[1] is not None else None,
                "quantity": wire_int(r[2]),
                "client": (str(r[3]).strip() if has_client and r[3] is not None else None),
                "rid": (str(r[-1]) if r[-1] is not None else None),
                "table": table,
            }
            # the book shows what still rests: QTOT is the order's total, QNGOM what of it has already traded (a partly executed order);
            # the total stays available as "total"
            if has_traded and r[2] is not None:
                done = r[4 if has_client else 3] or 0
                row["total"] = row["quantity"]
                row["quantity"] = wire_int(max(0, int(r[2]) - int(done)))
            out.append(row)
        return out

    tasks = [
        _fetch("NSC_TOMA", "DESC", buy_limit),
        _fetch("NSC_TOMV", "ASC", sell_limit),
    ]
    if include_stops:
        tasks.append(get_stop_orders(creds, isin))
    results = await asyncio.gather(*tasks, return_exceptions=True)

    buy_result, sell_result = results[0], results[1]
    stops_result = results[2] if include_stops else None

    if isinstance(buy_result, Exception):
        raise buy_result if isinstance(buy_result, OracleQueryError) else OracleQueryError(str(buy_result))
    if isinstance(sell_result, Exception):
        raise sell_result if isinstance(sell_result, OracleQueryError) else OracleQueryError(str(sell_result))
    buy_rows, buy_has_client, buy_has_traded = buy_result
    sell_rows, sell_has_client, sell_has_traded = sell_result

    result = {
        "isin": isin,
        "buy_orders": _to_rows(buy_rows, buy_has_client, buy_has_traded, "NSC_TOMA"),
        "sell_orders": _to_rows(sell_rows, sell_has_client, sell_has_traded, "NSC_TOMV"),
        "has_client_column": buy_has_client or sell_has_client,
        # item 7: live last-traded price, already resolved above (needed
        # first, to bound the buy/sell queries against it).
        "last_price": last_price,
    }

    # item 8: resting stop orders, bundled into the same poll (unless this
    # call is only a per-side "load more", which doesn't need them again).
    if include_stops:
        if isinstance(stops_result, Exception):
            logger.warning(f"get_order_book: stop-order lookup failed for {isin} (non-critical): {stops_result}")
            result["buy_stop_orders"] = []
            result["sell_stop_orders"] = []
        else:
            result["buy_stop_orders"] = stops_result["buy_stop_orders"]
            result["sell_stop_orders"] = stops_result["sell_stop_orders"]

    return result


async def get_book_holders(creds: UserOracleCredentials, isin: str, top: int = 24) -> Dict:
    """Who holds the book: the quantity still resting (QTOT - QNGOM) per client account (NCPTEOMSB) over the WHOLE book of the instrument
    (NSC_TOMA buy, NSC_TOMV sell; executed orders IMAJOM = 'X' left out; the same +/-20 % band around the price as the book itself), so a
    client's share is of everything resting, not of the 20 rows the page happens to show. The biggest `top` per side, the rest summed."""
    top = max(1, min(int(top), 100))
    imajom = "(IMAJOM IS NULL OR IMAJOM NOT LIKE 'X%')"
    try:
        last_price = await get_last_traded_price(creds, isin)
    except Exception:
        last_price = None
    band, params = "", {"isin": isin}
    if last_price is not None and last_price > 0:
        band = " AND POMSAI BETWEEN :lo AND :hi "
        params.update(lo=last_price * 0.8, hi=last_price * 1.2)

    async def side(table: str) -> Dict:
        rows, last_err = None, None
        for qty in ("QTOT - NVL(QNGOM, 0)", "QTOT"):
            try:
                rows = await _execute_query(
                    creds,
                    f"SELECT NVL(TRIM(NCPTEOMSB), '-'), SUM(GREATEST({qty}, 0)), COUNT(*) FROM {table} "
                    f"WHERE CVAL = :isin AND {imajom} {band} GROUP BY NVL(TRIM(NCPTEOMSB), '-') ORDER BY 2 DESC", params)
                break
            except OracleQueryError as e:
                if "ORA-00904" not in str(e):
                    raise
                last_err = e
        if rows is None:
            raise last_err
        items = [{"client": str(r[0]), "qty": float(r[1] or 0), "orders": int(r[2] or 0)} for r in rows if (r[1] or 0) > 0]
        head, rest = items[:top], items[top:]
        return {"total": sum(i["qty"] for i in items), "clients": len(items), "top": head,
                "rest": {"qty": sum(i["qty"] for i in rest), "clients": len(rest), "orders": sum(i["orders"] for i in rest)}}

    buy, sell = await asyncio.gather(side("NSC_TOMA"), side("NSC_TOMV"))
    return {"isin": isin, "buy": buy, "sell": sell}


# ---------------------------------------------------------------------------
# Order-row inspector (2026-10): the full DB row behind one order-book line.
# The book queries return ROWIDTOCHAR(ROWID) + the source table per row; this
# fetches that single row by ROWID (an index-free, O(1) block read) together
# with column metadata from the Oracle data dictionary, so the UI can show every
# field with a tooltip (type / size / precision / scale / nullable / comment)
# without us hard-coding a schema. Metadata is cached per (dsn,user,table).
# ---------------------------------------------------------------------------
INSPECTABLE_TABLES = ("NSC_TOMA", "NSC_TOMV", "NSC_TOCD", "NSC_TTRAN")
_RID_RE = re.compile(r"^[A-Za-z0-9+/]{18}$")
_meta_cache: Dict[str, Dict] = {}


def _jsonable(v):
    if v is None or isinstance(v, (int, float, str, bool)):
        return wire_int(v)
    if isinstance(v, bytes):
        return v.hex()
    if hasattr(v, "isoformat"):
        return v.isoformat(sep=" ")
    if hasattr(v, "read"):
        try:
            return v.read()
        except Exception:
            return None
    return str(v)


async def get_column_meta(creds: UserOracleCredentials, table: str) -> Dict[str, Dict]:
    """{COLUMN: {type,size,precision,scale,nullable,comment,pos}} from ALL_TAB_COLUMNS + ALL_COL_COMMENTS."""
    table = table.upper()
    if table not in INSPECTABLE_TABLES:
        raise OracleQueryError("table not inspectable")
    key = f"{_cache.fingerprint(creds.user, creds.password, creds.dsn)}:{table}"
    if key in _meta_cache:
        return _meta_cache[key]
    meta: Dict[str, Dict] = {}
    try:
        rows = await _execute_query(
            creds,
            "SELECT c.COLUMN_NAME, c.DATA_TYPE, c.DATA_LENGTH, c.DATA_PRECISION, c.DATA_SCALE, c.NULLABLE, "
            "c.COLUMN_ID, m.COMMENTS FROM ALL_TAB_COLUMNS c "
            "LEFT JOIN ALL_COL_COMMENTS m ON m.OWNER = c.OWNER AND m.TABLE_NAME = c.TABLE_NAME "
            "AND m.COLUMN_NAME = c.COLUMN_NAME WHERE c.TABLE_NAME = :t "
            "AND c.OWNER = (SELECT MIN(OWNER) KEEP (DENSE_RANK FIRST ORDER BY CASE WHEN OWNER = USER THEN 0 ELSE 1 END) "
            "FROM ALL_TAB_COLUMNS WHERE TABLE_NAME = :t) ORDER BY c.COLUMN_ID",
            {"t": table},
        )
        for r in rows:
            meta[str(r[0])] = {
                "type": r[1], "size": r[2], "precision": r[3], "scale": r[4],
                "nullable": (r[5] == "Y"), "pos": r[6], "comment": r[7],
            }
    except Exception as e:  # dictionary not readable: the row itself still renders using cursor.description
        logger.info(f"column metadata for {table} unavailable: {e}")
    if meta:
        _meta_cache[key] = meta
    return meta


async def get_order_row(creds: UserOracleCredentials, table: str, rid: str) -> Dict:
    table = (table or "").upper()
    if table not in INSPECTABLE_TABLES:
        raise OracleQueryError("table not inspectable")
    if not _RID_RE.match(rid or ""):
        raise OracleQueryError("bad row id")
    info: Dict = {}
    rows = await _execute_query(
        creds, f"SELECT * FROM {table} WHERE ROWID = CHARTOROWID(:rid)", {"rid": rid}, info=info
    )
    names = info.get("columns") or []
    meta = await get_column_meta(creds, table)
    if not names:
        names = list(meta.keys())
    if not rows:
        return {"table": table, "rid": rid, "found": False, "columns": [], "values": []}
    row = rows[0]
    cols = []
    for i, n in enumerate(names):
        m = meta.get(n, {})
        cols.append({"name": n, **{k: m.get(k) for k in ("type", "size", "precision", "scale", "nullable", "comment")}})
    return {
        "table": table, "rid": rid, "found": True, "columns": cols,
        "values": [_jsonable(v) for v in row],
        "meta_source": "dictionary" if meta else "cursor",
    }


class BoundOracleRefData:
    """
    Lightweight per-request wrapper binding ONE user's credentials to the
    module-level query functions above, so callers that expect a simple
    method-call style (like order_generator.py's `refdata.get_instrument(isin)`)
    don't need to know anything about explicit credential passing or the
    per-user architecture. Construct one of these per request, right after
    loading + decrypting that user's UserDbConfig row -- never share it
    across requests/users.
    """
    def __init__(self, creds: UserOracleCredentials):
        self.creds = creds

    # Reference lookups (instrument master, brokers, accounts) change rarely: served from the shared cache
    # (cache.py) keyed by a fingerprint of THESE credentials, so only users of the same Oracle account share
    # entries. ORACLE_REF_CACHE_SECONDS=0 turns it off.
    def _ck(self, kind: str, *args) -> str:
        c = self.creds
        return f"oref:{kind}:{_cache.fingerprint(c.user, c.password, c.dsn)}:" + ":".join(str(a) for a in args)

    async def _cached(self, kind: str, args: tuple, loader):
        ttl = _REF_CACHE_SECONDS
        if ttl <= 0:
            return await loader()
        return await _cache.shared.get_or_load(self._ck(kind, *args), loader, ttl)

    async def get_instrument(self, cval_isin: str) -> Optional[Dict]:
        return await self._cached("inst", (cval_isin,), lambda: get_instrument(self.creds, cval_isin))

    async def search_instruments(self, query: str = "", limit: int = 20) -> List[Dict]:
        return await self._cached("sinst", (query, limit), lambda: search_instruments(self.creds, query, limit))

    async def search_brokers(self, query: str = "", limit: int = 20) -> List[str]:
        return await self._cached("sbrk", (query, limit), lambda: search_brokers(self.creds, query, limit))

    async def search_accounts(self, query: str = "", limit: int = 1000) -> List[str]:
        return await self._cached("sacc", (query, limit), lambda: search_accounts(self.creds, query, limit))

    async def search_positions(self, query: str = "", limit: int = 20) -> List[Dict]:
        return await search_positions(self.creds, query, limit)

    async def query_positions(self, where_clause: str = "", limit: int = 0, columnar: bool = False, filter_def: Optional[dict] = None) -> Dict:
        return await query_positions(self.creds, where_clause, limit, columnar, filter_def)

    async def get_market_summary(self) -> Dict:
        return await get_market_summary(self.creds)

    async def get_order_row(self, table: str, rid: str) -> Dict:
        return await get_order_row(self.creds, table, rid)

    async def get_order_book(self, isin: str, buy_limit: int = 20, sell_limit: int = 20, include_stops: bool = True) -> Dict:
        return await get_order_book(self.creds, isin, buy_limit, sell_limit, include_stops)

    async def get_last_traded_price(self, isin: str) -> Optional[float]:
        return await get_last_traded_price(self.creds, isin)

    async def get_book_holders(self, isin: str) -> Dict:
        return await get_book_holders(self.creds, isin)

    async def get_stop_orders(self, isin: str, limit: int = 100) -> Dict:
        return await get_stop_orders(self.creds, isin, limit)

    async def test_connection(self) -> dict:
        return await test_connection(self.creds)
