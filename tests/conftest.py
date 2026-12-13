import asyncio

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.database import Base, create_tables, engine
from app.db.models import *  # noqa: F401,F403 — registers all models with Base
from app.orchestrator.graph import get_checkpointer

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture(autouse=True, scope="session")
def _ensure_app_tables():
    """Reset the real app DB to a clean slate once per test session.

    Several tests write to the app's file-based DB via SessionLocal (orchestrator
    nodes and route handlers run outside the request-scoped db_session fixture).
    Dropping and recreating all tables guarantees no rows leak across pytest runs
    — e.g. a pending ApprovalRequest from a prior HITL test must not make
    test_list_pending_approvals_empty fail.
    """

    async def _reset() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await create_tables()

    loop = asyncio.new_event_loop()
    loop.run_until_complete(_reset())
    loop.close()
    get_checkpointer().clear()


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine(TEST_DB_URL, echo=False)
    async_session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_session() as session:
        yield session
    await engine.dispose()
