"""Out-of-range ids / NUL bytes that reach Postgres are the caller's mistake: 422, not 500 (scenario endpoint wrapper)."""
import asyncio, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:y@127.0.0.1:1/z")
import pytest
from fastapi import HTTPException
from sqlalchemy.exc import DataError, OperationalError, DBAPIError
from scenarios.api import _wrap


def _call(exc):
    async def f():
        raise exc
    return asyncio.run(_wrap(f)())


def test_data_error_is_422():
    with pytest.raises(HTTPException) as e:
        _call(DataError("select 1", {}, Exception("integer out of range")))
    assert e.value.status_code == 422 and "out of range" in e.value.detail


def test_transient_error_propagates_for_503_handler():
    with pytest.raises(OperationalError):
        _call(OperationalError("select 1", {}, Exception("conn")))


def test_other_db_error_hides_details():
    with pytest.raises(HTTPException) as e:
        _call(DBAPIError("select secret FROM t", {}, Exception("boom")))
    assert e.value.status_code == 500 and "select" not in e.value.detail.lower()
