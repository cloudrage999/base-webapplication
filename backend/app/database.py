# backend/database.py
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.pool import AsyncAdaptedQueuePool
from config import settings

# Pool sizing: the platform's own PostgreSQL traffic is sign-in, sessions, configuration, audit, administration and
# the workspace. A product with heavy database work should size this with DB_POOL_SIZE / DB_MAX_OVERFLOW (raise them
# if the logs show pool-exhaustion warnings).
import os
_DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "20"))
_DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", "40"))

# A query that runs longer than this is cancelled by Postgres (a stuck query can no longer hold one of the few connections forever).
# 60 s is far above any normal request here; raise DB_STATEMENT_TIMEOUT_MS for a huge import, 0 disables.
_DB_STATEMENT_TIMEOUT_MS = int(os.getenv("DB_STATEMENT_TIMEOUT_MS", "60000"))
_CONNECT_ARGS = ({"server_settings": {"statement_timeout": str(_DB_STATEMENT_TIMEOUT_MS), "application_name": "appbase"}}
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