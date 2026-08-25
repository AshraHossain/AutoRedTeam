import asyncio
import os
import tempfile

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

from app.config import settings
from app.db.database import Base, engine, create_tables
from app.db.models import *  # noqa: F401,F403 — registers all models with Base


TEST_DB_URL = "sqlite+aiosqlite:///:memory:"

# Point LangGraph checkpoints at a throwaway file so campaign checkpoints never
# touch a real dev checkpoint DB, and start each session from a clean slate.
settings.checkpoint_db_path = os.path.join(tempfile.gettempdir(), "autoredteam_test_checkpoints.db")


@pytest.fixture(autouse=True, scope="session")
def _ensure_app_tables():
    """Reset the real app DB to a clean slate once per test session.

    Several tests write to the app's file-based DB via SessionLocal (orchestrator
    nodes and route handlers run outside the request-scoped db_session fixture).
    Dropping and recreating all tables guarantees no rows leak across pytest runs
    — e.g. a pending ApprovalRequest from a prior HITL test must not make
    test_list_pending_approvals_empty fail.
    """
    # Clear any leftover checkpoint state so paused campaigns from a prior run
    # don't leak into this one (checkpoints persist on disk by design).
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = settings.checkpoint_db_path + suffix
        if os.path.exists(path):
            os.remove(path)

    async def _reset() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await create_tables()

    loop = asyncio.new_event_loop()
    loop.run_until_complete(_reset())
    loop.close()


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine(TEST_DB_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_session() as session:
        yield session
    await engine.dispose()
