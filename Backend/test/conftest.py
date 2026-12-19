import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlmodel import SQLModel

# Ensure root and Backend are in sys.path
BASE_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BASE_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from Backend.app.database.session import get_session
from Backend.app.main import app
from Backend.test import example

# In-memory test database for fast, isolated async testing
engine = create_async_engine(url="sqlite+aiosqlite:///:memory:", echo=False)
test_session = sessionmaker(
    bind=engine, class_=AsyncSession, expire_on_commit=False,
)


class FakeRedisState:
    """In-memory stand-in for Redis DB 0 (blacklist), DB 1 (OTP), and DB 2 (SETNX locks)."""

    def __init__(self):
        self.blacklist: dict[str, int] = {}
        self.otps: dict[str, str] = {}
        self.locks: dict[str, str] = {}

    def reset(self):
        self.blacklist.clear()
        self.otps.clear()
        self.locks.clear()


redis_state = FakeRedisState()


async def get_session_override():
    async with test_session() as session:
        yield session


@pytest_asyncio.fixture(scope="session")
async def redis_store():
    return redis_state


@pytest_asyncio.fixture(scope="session")
async def db_session_factory():
    return test_session


@pytest_asyncio.fixture(scope="session")
async def client():
    async with AsyncClient(
        transport=ASGITransport(app),
        base_url="http://test",
    ) as client:
        yield client


@pytest_asyncio.fixture(scope="session", autouse=True)
async def setup_and_teardown():
    app.dependency_overrides[get_session] = get_session_override

    from Backend.app.api import dependencies as deps_module
    from Backend.app.api.routers import admin as admin_router
    from Backend.app.api.routers import delivery_partner as partner_router
    from Backend.app.api.routers import seller as seller_router
    from Backend.app.database import redis as redis_module
    from Backend.app.services import shipment as shipment_service
    from Backend.app.services import shipment_event as event_service
    from Backend.app.worker import tasks as worker_tasks

    async def fake_add_jti(jti: str, ttl: int = 604800):
        redis_state.blacklist[jti] = ttl

    async def fake_is_jti_blacklisted(jti: str) -> bool:
        return jti in redis_state.blacklist

    async def fake_add_otp(id, code: int, ttl: int = 1800):
        redis_state.otps[str(id)] = str(code)

    async def fake_get_otp(id) -> str | None:
        return redis_state.otps.get(str(id))

    async def fake_delete_otp(id) -> None:
        redis_state.otps.pop(str(id), None)

    async def fake_acquire_lock(key: str, token: str, ttl: int = 30) -> bool:
        if key in redis_state.locks:
            return False
        redis_state.locks[key] = token
        return True

    async def fake_release_lock(key: str, token: str) -> bool:
        if redis_state.locks.get(key) == token:
            del redis_state.locks[key]
            return True
        return False

    # Patch module references
    redis_module.add_jti_to_blacklist = fake_add_jti
    redis_module.is_jti_blacklisted = fake_is_jti_blacklisted
    redis_module.add_shipment_verification_code = fake_add_otp
    redis_module.get_shipment_verification_code = fake_get_otp
    redis_module.delete_shipment_verification_code = fake_delete_otp
    redis_module.acquire_dispatch_lock = fake_acquire_lock
    redis_module.release_dispatch_lock = fake_release_lock

    deps_module.is_jti_blacklisted = fake_is_jti_blacklisted
    seller_router.add_jti_to_blacklist = fake_add_jti
    partner_router.add_jti_to_blacklist = fake_add_jti
    admin_router.add_jti_to_blacklist = fake_add_jti

    event_service.add_shipment_verification_code = fake_add_otp
    shipment_service.get_shipment_verification_code = fake_get_otp
    shipment_service.delete_shipment_verification_code = fake_delete_otp
    shipment_service.acquire_dispatch_lock = fake_acquire_lock
    shipment_service.release_dispatch_lock = fake_release_lock

    # Prevent real SMTP / Twilio / Celery broker calls during tests
    worker_tasks.send_email_with_template.delay = MagicMock()
    worker_tasks.send_sms.delay = MagicMock()
    worker_tasks.send_mail.delay = MagicMock()

    async with engine.begin() as connection:
        from Backend.app.database.models import (  # noqa: F401
            Admin,
            DeliveryPartner,
            Location,
            Review,
            Seller,
            Shipment,
            ShipmentEvent,
            Tag,
        )
        await connection.run_sync(SQLModel.metadata.create_all)

    async with test_session() as session:
        await example.create_test_data(session)

    yield

    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.drop_all)

    redis_state.reset()
    app.dependency_overrides.clear()


@pytest_asyncio.fixture(scope="session")
async def seller_token(client: AsyncClient):
    response = await client.post(
        "/seller/token",
        data={
            "grant_type": "password",
            "username": example.SELLER["email"],
            "password": example.SELLER["password"],
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    return data["access_token"]


@pytest_asyncio.fixture(scope="session")
async def partner_token(client: AsyncClient):
    response = await client.post(
        "/partner/token",
        data={
            "grant_type": "password",
            "username": example.DELIVERY_PARTNER["email"],
            "password": example.DELIVERY_PARTNER["password"],
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    return data["access_token"]


@pytest_asyncio.fixture(scope="session")
async def admin_token(client: AsyncClient):
    response = await client.post(
        "/admin/token",
        data={
            "grant_type": "password",
            "username": example.ADMIN["email"],
            "password": example.ADMIN["password"],
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    return data["access_token"]
