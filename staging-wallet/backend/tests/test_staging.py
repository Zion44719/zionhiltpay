import uuid
from pathlib import Path

import pytest
import psycopg2
from sqlalchemy.engine import make_url

from app.core.config import Settings
from scripts.deploy_database import upgrade


def staging(**overrides):
    config = dict(_env_file=None, APP_ENV="staging", DEBUG=False, PUBLIC_ORIGIN="https://staging.example.com/",
                  AUTO_CREATE_SCHEMA=False, JWT_SECRET_KEY="test-signing-key-" * 3, PAYMENT_PROVIDER="paystack",
                  PAYSTACK_MODE="test", PAYSTACK_SECRET_KEY="rk_test_fake", PAYSTACK_WEBHOOK_SECRET="whsec_fake")
    config.update(overrides)
    return Settings(**config)


def test_staging_derives_same_origin_and_render_postgres_drivers():
    config = staging(DATABASE_URL="postgresql://user:pa%40ss@private-db/staging",
                     SYNC_DATABASE_URL="postgres://user:pa%40ss@private-db/staging")
    config.validate_payments()
    assert make_url(config.DATABASE_URL).drivername == "postgresql+asyncpg"
    assert make_url(config.SYNC_DATABASE_URL).drivername == "postgresql+psycopg2"
    assert make_url(config.DATABASE_URL).password == "pa@ss"
    assert config.PAYSTACK_CALLBACK_URL == "https://staging.example.com/deposit"
    assert config.CORS_ORIGINS == ["https://staging.example.com"]


def test_neon_urls_preserve_channel_binding_and_require_verified_tls():
    raw = "postgresql://user:pa%40ss@ep-example.us-west-2.aws.neon.tech/staging?sslmode=require&channel_binding=require"
    config = staging(DATABASE_URL=raw, SYNC_DATABASE_URL=raw)
    asynchronous, synchronous = make_url(config.DATABASE_URL), make_url(config.SYNC_DATABASE_URL)
    assert asynchronous.drivername == "postgresql+psycopg"
    assert synchronous.drivername == "postgresql+psycopg2"
    for url in (asynchronous, synchronous):
        assert url.password == "pa@ss"
        assert url.query["sslmode"] == "verify-full"
        assert url.query["channel_binding"] == "require"
        assert Path(url.query["sslrootcert"]).is_file()


def test_neon_migrations_refuse_transaction_pooler_and_configuration_hides_credentials():
    raw = "postgresql://user:private-test-password@ep-example-pooler.us-west-2.aws.neon.tech/staging"
    with pytest.raises(ValueError) as caught:staging(SYNC_DATABASE_URL=raw)
    assert "direct Neon endpoint" in str(caught.value)
    assert "private-test-password" not in str(caught.value)
    with pytest.raises(ValueError):staging(DATABASE_URL=raw+"?sslmode=disable")


def test_psycopg_async_driver_connects_to_postgres(database):
    import asyncio, os, sys
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy import text
    from sqlalchemy.pool import NullPool
    url=make_url(os.environ["TEST_DATABASE_URL"]).set(drivername="postgresql+psycopg")
    async def run():
        engine=create_async_engine(url,poolclass=NullPool,connect_args={"prepare_threshold":None})
        try:
            async with engine.connect() as connection:
                assert (await connection.execute(text("SELECT 1"))).scalar_one()==1
        finally:await engine.dispose()
    if sys.platform == "win32":
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:runner.run(run())
    else:
        asyncio.run(run())


@pytest.mark.parametrize("overrides", [{"PAYSTACK_MODE":"live","PAYSTACK_SECRET_KEY":"sk_live_fake"},
    {"PAYSTACK_SECRET_KEY":"sk_live_fake"}, {"PAYMENT_PROVIDER":"mock"}, {"DEBUG":True},
    {"JWT_SECRET_KEY":"short"}, {"PUBLIC_ORIGIN":""}, {"PUBLIC_ORIGIN":"http://staging.example.com"},
    {"PAYSTACK_WEBHOOK_SECRET":""}, {"AUTO_CREATE_SCHEMA":True}])
def test_staging_refuses_unsafe_or_live_configuration(overrides):
    with pytest.raises(ValueError):staging(**overrides).validate_payments()


def test_shared_process_worker_is_not_a_production_mode():
    with pytest.raises(ValueError, match="shared-process worker"):
        staging(APP_ENV="production", PAYMENT_WORKER_IN_PROCESS=True).validate_payments()


@pytest.mark.parametrize("fail", [False, True])
def test_free_preview_worker_lifecycle_and_readiness(database, monkeypatch, fail):
    import asyncio
    from fastapi.testclient import TestClient
    from app import main
    from app.core.config import settings
    from scripts import payment_worker
    from pydantic import SecretStr
    config = dict(APP_ENV="staging", DEBUG=False, PUBLIC_ORIGIN="https://staging.example.com",
                  AUTO_CREATE_SCHEMA=False, JWT_SECRET_KEY="private-test-key-" * 3,
                  PAYMENT_PROVIDER="paystack", PAYSTACK_MODE="test", PAYMENT_WORKER_IN_PROCESS=True,
                  PAYSTACK_SECRET_KEY=SecretStr("rk_test_fake"), PAYSTACK_WEBHOOK_SECRET=SecretStr("whsec_fake"))
    for key,value in config.items():monkeypatch.setattr(settings,key,value)
    monkeypatch.setattr(main,"engine",database[1])
    events=[]
    async def run(args):
        events.append("started")
        try:
            if fail:raise RuntimeError("simulated worker failure")
            await asyncio.Event().wait()
        finally:events.append("stopped")
    monkeypatch.setattr(payment_worker,"run",run)
    with TestClient(main.app) as client:
        response=client.get('/api/ready')
        assert response.status_code==(503 if fail else 200)
        assert events[0]=="started"
    assert events==["started","stopped"]


def test_deploy_migrations_initialize_fresh_database_and_repeat_without_touching_existing_history(database):
    import os
    schema = "deploy_" + uuid.uuid4().hex
    url = make_url(os.environ["TEST_DATABASE_URL"]).set(drivername="postgresql")
    connection = psycopg2.connect(url.render_as_string(hide_password=False))
    connection.autocommit = True
    try:
        with connection.cursor() as cursor:
            cursor.execute(f'CREATE SCHEMA "{schema}"')
            cursor.execute(f'SET search_path TO "{schema}", public')
        # The integration DB's public schema already contains the local sandbox
        # tables. Restrict to the fresh schema while resolving extension functions
        # explicitly via the extension schemas used by this cluster.
        directory = Path(__file__).resolve().parents[2] / "db"
        with connection.cursor() as cursor:
            cursor.execute("SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='uuid-ossp'")
            extension_schema=cursor.fetchone()[0]
            cursor.execute("SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='citext'")
            citext_schema=cursor.fetchone()[0]
            cursor.execute(f'SET search_path TO "{schema}"')
        # Test fresh SQL in isolation; qualify only UUID extension functions so
        # public sandbox tables cannot masquerade as initialized staging tables.
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as temporary:
            root=Path(temporary);(root/'migrations').mkdir()
            schema_sql=(directory/'schema.sql').read_text(encoding='utf-8').replace('uuid_generate_v4()',f'"{extension_schema}".uuid_generate_v4()')
            schema_sql=schema_sql.replace('CITEXT',f'"{citext_schema}".citext')
            (root/'schema.sql').write_text(schema_sql,encoding='utf-8')
            for file in (directory/'migrations').glob('*.sql'):
                (root/'migrations'/file.name).write_text(file.read_text(),encoding='utf-8')
            upgrade(connection,root)
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM users");assert cursor.fetchone()[0]==0
                cursor.execute("SELECT count(*) FROM deployment_migrations");assert cursor.fetchone()[0]==3
                cursor.execute("SELECT bool_and(balance=0) FROM accounts");assert cursor.fetchone()[0]
            upgrade(connection,root)
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM deployment_migrations");assert cursor.fetchone()[0]==3
            file=root/'migrations/003_blocked_withdrawals.sql'
            file.write_text(file.read_text()+'\n-- changed applied migration',encoding='utf-8')
            with pytest.raises(RuntimeError,match='previously applied migration changed'):
                upgrade(connection,root)
    finally:
        with connection.cursor() as cursor:cursor.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        connection.close()
