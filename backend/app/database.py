# backend/database.py
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.pool import AsyncAdaptedQueuePool
from config import settings

# SCALABILITY (2026-08, multi-user audit): Postgres is NOT a hot path in
# this app -- order sending/responses/stats all go through Redis, and
# audit logging (the one thing that fires per-user-action) writes here
# only for session/config/user-management events (login, logout, hub
# config changes, ...), never per-order (checked: bulk sends never touch
# audit_log at all). So this pool mainly needs to cover concurrent LOGINS
# and admin-panel usage, not sustained order-flow load. Bumped modestly
# for headroom (e.g. many users logging in around the same time) rather
# than because this was measured as a bottleneck -- raise further via
# DB_POOL_SIZE/DB_MAX_OVERFLOW if you see pool-exhaustion warnings in logs.
import os
_DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "20"))
_DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", "40"))

# A query that runs longer than this is cancelled by Postgres (a stuck query can no longer hold one of the few connections forever).
# 60 s is far above any normal request here; raise DB_STATEMENT_TIMEOUT_MS for a huge import, 0 disables.
_DB_STATEMENT_TIMEOUT_MS = int(os.getenv("DB_STATEMENT_TIMEOUT_MS", "60000"))
_CONNECT_ARGS = ({"server_settings": {"statement_timeout": str(_DB_STATEMENT_TIMEOUT_MS), "application_name": "marketsim"}}
                 if str(settings.DATABASE_URL).startswith("postgresql+asyncpg") and _DB_STATEMENT_TIMEOUT_MS > 0 else {})

engine = create_async_engine(
    settings.DATABASE_URL,
    connect_args=_CONNECT_ARGS,
    echo=os.getenv("SQL_ECHO") == "1",          # opt-in: logging every statement cost ~7% CPU per request in load tests
    poolclass=AsyncAdaptedQueuePool,
    pool_size=_DB_POOL_SIZE,
    max_overflow=_DB_MAX_OVERFLOW,
    pool_pre_ping=os.getenv("DB_POOL_PRE_PING", "1") != "0",   # one extra round trip per checkout; keeps a restarted Postgres from failing requests
    pool_recycle=int(os.getenv("DB_POOL_RECYCLE_S", "1800")),
)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

async def get_db():
    """Dependency for FastAPI routes"""
    async with AsyncSessionLocal() as session:
        yield session