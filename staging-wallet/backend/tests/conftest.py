"""API regressions against an isolated schema in a disposable PostgreSQL DB.

Set TEST_DATABASE_URL=postgresql://user:password@localhost:55432/postgres.
Only a unique test_auth_<uuid> schema is created/truncated/dropped.
"""
import asyncio
import os
import sys
from pathlib import Path
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import main
from app.core.database import Base, get_db
from app.core.limiter import limiter
from app.services import otp_service


@pytest.fixture(autouse=True)
def identity_storage_keys(monkeypatch):
    from cryptography.fernet import Fernet
    from pydantic import SecretStr
    from app.core.config import settings
    import secrets
    monkeypatch.setattr(settings, 'DATA_ENCRYPTION_KEY', SecretStr(Fernet.generate_key().decode()))
    monkeypatch.setattr(settings, 'IDENTITY_FINGERPRINT_KEY', SecretStr(secrets.token_urlsafe(48)))


@pytest.fixture(scope="module")
def database():
    raw_url = os.environ.get("TEST_DATABASE_URL")
    if not raw_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL auth integration tests")
    base_url = make_url(raw_url)
    schema = f"test_auth_{uuid.uuid4().hex}"
    admin_engine = create_engine(base_url.set(drivername="postgresql+psycopg2"), poolclass=NullPool)
    with admin_engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    sync_engine = create_engine(
        base_url.set(drivername="postgresql+psycopg2"), poolclass=NullPool,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    async_engine = create_async_engine(
        base_url.set(drivername="postgresql+asyncpg"), poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    with sync_engine.begin() as conn:
        Base.metadata.create_all(conn)
    try:
        yield sync_engine, async_engine, schema
    finally:
        sync_engine.dispose()
        asyncio.run(async_engine.dispose())
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


@pytest.fixture
def api(database, monkeypatch):
    sync_engine, async_engine, schema = database
    with sync_engine.begin() as conn:
        tables = ", ".join(f'"{schema}"."{t.name}"' for t in Base.metadata.sorted_tables)
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    sessions = async_sessionmaker(async_engine, expire_on_commit=False, autoflush=False)

    async def override_db():
        async with sessions() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    deliveries = []

    async def deliver(target, code, purpose):
        deliveries.append((target, code, purpose))

    monkeypatch.setattr(main, "engine", async_engine)
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(otp_service, "_deliver_email", deliver)
    monkeypatch.setattr(otp_service, "_deliver_sms", deliver)
    limiter.reset()
    main.app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(main.app, raise_server_exceptions=False) as client:
            yield client, sync_engine, deliveries
    finally:
        main.app.dependency_overrides.clear()
        limiter.reset()

