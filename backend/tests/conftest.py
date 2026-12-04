import os
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.database import Base, get_db_session
from app.main import create_app

DEFAULT_TEST_DATABASE_URL = (
    "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test"
)


def get_test_database_url() -> str:
    """Return the dedicated test database URL, guarding against touching dev DB."""
    url = os.environ.get("DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    db_name = url.rsplit("/", 1)[-1].split("?", 1)[0]
    if not db_name.endswith("_test"):
        raise RuntimeError(
            f"Refusing to run DB tests against non-test database '{db_name}'. "
            "Set DATABASE_URL to a '*_test' database such as tuneflow_test."
        )
    return url


@pytest.fixture()
async def db_engine() -> AsyncIterator[AsyncEngine]:
    """Provide an isolated async engine bound to tuneflow_test with clean schema."""
    import app.models  # noqa: F401

    engine = create_async_engine(get_test_database_url(), pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture()
async def db_session(db_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Yield an AsyncSession for integration and API tests."""
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as session:
        yield session


@pytest.fixture()
def app() -> FastAPI:
    """Create a fresh FastAPI application instance for each test."""
    return create_app()


@pytest.fixture()
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """Yield an AsyncClient wired directly to the FastAPI ASGI app."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client


@pytest.fixture()
async def db_client(app: FastAPI, db_session: AsyncSession) -> AsyncIterator[httpx.AsyncClient]:
    """Yield an AsyncClient whose DB dependency points to the dedicated test session."""

    async def _override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_session
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client
