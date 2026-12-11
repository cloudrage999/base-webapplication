"""Timestamps written to the database must carry their time zone.

Every DateTime column here is `timestamp with time zone`. A naive `datetime.utcnow()` written into one is read by
PostgreSQL in the *session* time zone, so on a server set to Asia/Tehran a login at 22:36 UTC was stored as 22:36
Tehran time, 3.5 hours early, and the Admin tab showed the wrong last-login time. Write `datetime.now(timezone.utc)`.
"""
import pathlib
import re

APP = pathlib.Path(__file__).resolve().parent.parent / "app"
# `<obj>.<column> = datetime.utcnow()` -- an ORM attribute set from a naive time
ASSIGN = re.compile(r"\b(?!self\.)\w+\.\w+\s*=\s*datetime\.utcnow\(\)")  # self.x is in-memory state, not a column
# a naive cutoff compared with a column in a query
CUTOFF = re.compile(r"\.where\([^)]*<\s*cutoff")


def test_no_naive_utc_written_to_orm_columns():
    bad = []
    for p in APP.rglob("*.py"):
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if ASSIGN.search(line):
                bad.append(f"{p.relative_to(APP)}:{n}: {line.strip()}")
    assert not bad, "write datetime.now(timezone.utc) instead:\n" + "\n".join(bad)


def test_audit_retention_cutoff_is_aware():
    src = (APP / "audit_log.py").read_text(encoding="utf-8")
    assert CUTOFF.search(src)
    assert "cutoff = datetime.now(timezone.utc)" in src
