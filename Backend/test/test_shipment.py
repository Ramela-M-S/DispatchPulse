import pytest
from httpx import AsyncClient
from sqlalchemy import select

try:
    from Backend.app.database.models import DeliveryPartner, Seller, Shipment, ShipmentStatus
    from Backend.test import example
except ImportError:
    from app.database.models import DeliveryPartner, Seller, Shipment, ShipmentStatus
    import example

base_url = "/shipment/"


@pytest.mark.asyncio
async def test_submit_shipment_unauthorized(client: AsyncClient):
    """Verify that unauthenticated shipment creation is rejected with 401/403."""
    response = await client.post(base_url, json={})
    assert response.status_code in (401, 403)


@pytest.mark.asyncio
async def test_seller_profile(client: AsyncClient, seller_token: str):
    """Verify seller profile retrieval using JWT bearer token."""
    response = await client.get(
        "/seller/me",
        headers={"Authorization": f"Bearer {seller_token}"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["email"] == example.SELLER["email"]
    assert data["name"] == example.SELLER["name"]


@pytest.mark.asyncio
async def test_delivery_partner_profile(client: AsyncClient, partner_token: str):
    """Verify delivery partner profile retrieval."""
    response = await client.get(
        "/partner/me",
        headers={"Authorization": f"Bearer {partner_token}"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["email"] == example.DELIVERY_PARTNER["email"]
    assert data["max_handling_capacity"] == example.DELIVERY_PARTNER["max_handling_capacity"]


@pytest.mark.asyncio
async def test_rbac_three_tiers(
    client: AsyncClient,
    seller_token: str,
    partner_token: str,
    admin_token: str,
):
    """Verify 3-tier RBAC enforces role boundaries across Seller, Partner, and Admin."""
    # Cross-role access must be rejected
    assert (
        await client.get("/partner/me", headers={"Authorization": f"Bearer {seller_token}"})
    ).status_code == 401
    assert (
        await client.get("/seller/me", headers={"Authorization": f"Bearer {partner_token}"})
    ).status_code == 401
    assert (
        await client.get("/admin/shipments", headers={"Authorization": f"Bearer {seller_token}"})
    ).status_code == 401
    assert (
        await client.get("/admin/shipments", headers={"Authorization": f"Bearer {partner_token}"})
    ).status_code == 401

    # Admin can inspect platform-wide resources
    admin_me = await client.get("/admin/me", headers={"Authorization": f"Bearer {admin_token}"})
    assert admin_me.status_code == 200
    assert admin_me.json()["email"] == example.ADMIN["email"]

    assert (
        await client.get("/admin/shipments", headers={"Authorization": f"Bearer {admin_token}"})
    ).status_code == 200
    assert (
        await client.get("/admin/partners", headers={"Authorization": f"Bearer {admin_token}"})
    ).status_code == 200


@pytest.mark.asyncio
async def test_logout_blacklists_token_with_ttl(client: AsyncClient, redis_store):
    """Verify logout blacklists the JWT JTI in Redis with a positive TTL."""
    login = await client.post(
        "/seller/token",
        data={
            "grant_type": "password",
            "username": example.SELLER["email"],
            "password": example.SELLER["password"],
        },
    )
    assert login.status_code == 200
    fresh_token = login.json()["access_token"]

    me_before = await client.get(
        "/seller/me",
        headers={"Authorization": f"Bearer {fresh_token}"},
    )
    assert me_before.status_code == 200

    logout = await client.get(
        "/seller/logout",
        headers={"Authorization": f"Bearer {fresh_token}"},
    )
    assert logout.status_code == 200
    assert len(redis_store.blacklist) >= 1
    assert all(ttl > 0 for ttl in redis_store.blacklist.values())

    me_after = await client.get(
        "/seller/me",
        headers={"Authorization": f"Bearer {fresh_token}"},
    )
    assert me_after.status_code == 401


@pytest.mark.asyncio
async def test_idempotent_shipment_dispatch_prevents_duplicates(
    client: AsyncClient,
    seller_token: str,
    redis_store,
    db_session_factory,
):
    """Retrying POST /shipment/ with the same Idempotency-Key returns the same shipment."""
    headers = {
        "Authorization": f"Bearer {seller_token}",
        "Idempotency-Key": "order-idem-001",
    }

    first = await client.post(base_url, json=example.SHIPMENT, headers=headers)
    assert first.status_code == 200
    first_id = first.json()["id"]

    # Sequential retry with same Idempotency-Key must return identical shipment ID
    second = await client.post(base_url, json=example.SHIPMENT, headers=headers)
    assert second.status_code == 200
    assert second.json()["id"] == first_id

    # Lock must have been released after completion
    assert len(redis_store.locks) == 0

    async with db_session_factory() as session:
        rows = (
            await session.scalars(
                select(Shipment).where(Shipment.idempotency_key == "order-idem-001")
            )
        ).all()
        assert len(rows) == 1


@pytest.mark.asyncio
async def test_dispatch_lock_contention_returns_409(
    client: AsyncClient,
    seller_token: str,
    redis_store,
    db_session_factory,
):
    """Concurrent retry holding the Redis SETNX lock is rejected with 409 Conflict."""
    async with db_session_factory() as session:
        seller = await session.scalar(
            select(Seller).where(Seller.email == example.SELLER["email"])
        )
        lock_key = f"{seller.id}:order-locked-001"

    redis_store.locks[lock_key] = "other-worker-token"
    try:
        response = await client.post(
            base_url,
            json=example.SHIPMENT,
            headers={
                "Authorization": f"Bearer {seller_token}",
                "Idempotency-Key": "order-locked-001",
            },
        )
        assert response.status_code == 409
    finally:
        redis_store.locks.pop(lock_key, None)


@pytest.mark.asyncio
async def test_atomic_delivery_transition_and_otp_lifecycle(
    client: AsyncClient,
    seller_token: str,
    partner_token: str,
    redis_store,
    db_session_factory,
):
    """Verify OTP enforcement, OTP deletion, atomic state guards, and capacity recovery."""
    # 1. Create shipment
    create_response = await client.post(
        base_url,
        json=example.SHIPMENT,
        headers={
            "Authorization": f"Bearer {seller_token}",
            "Idempotency-Key": "order-lifecycle-001",
        },
    )
    assert create_response.status_code == 200
    shipment_id = create_response.json()["id"]

    # 2. Cannot jump straight from placed -> delivered (or without OTP)
    invalid_jump = await client.patch(
        base_url,
        params={"id": shipment_id},
        json={"status": "delivered", "verification_code": "None"},
        headers={"Authorization": f"Bearer {partner_token}"},
    )
    assert invalid_jump.status_code == 401

    # 3. Transition placed -> out_for_delivery generates OTP in Redis
    ofd_response = await client.patch(
        base_url,
        params={"id": shipment_id},
        json={"status": "out_for_delivery", "location": 11004},
        headers={"Authorization": f"Bearer {partner_token}"},
    )
    assert ofd_response.status_code == 200
    otp = redis_store.otps.get(shipment_id)
    assert otp is not None and len(otp) == 6

    # 4. Wrong OTP rejected
    wrong_otp = await client.patch(
        base_url,
        params={"id": shipment_id},
        json={"status": "delivered", "verification_code": "000000"},
        headers={"Authorization": f"Bearer {partner_token}"},
    )
    assert wrong_otp.status_code == 401

    # 5. Valid OTP completes delivery and deletes OTP from Redis
    delivered = await client.patch(
        base_url,
        params={"id": shipment_id},
        json={"status": "delivered", "verification_code": otp},
        headers={"Authorization": f"Bearer {partner_token}"},
    )
    assert delivered.status_code == 200
    assert shipment_id not in redis_store.otps

    # 6. Duplicate delivery attempt rejected (OTP gone -> 401, and even with OTP re-seeded -> 409)
    redis_store.otps[shipment_id] = otp
    dup_delivered = await client.patch(
        base_url,
        params={"id": shipment_id},
        json={"status": "delivered", "verification_code": otp},
        headers={"Authorization": f"Bearer {partner_token}"},
    )
    assert dup_delivered.status_code == 409
    redis_store.otps.pop(shipment_id, None)

    # 7. Cannot cancel an already delivered shipment
    cancel_after_delivery = await client.get(
        "/shipment/cancel",
        params={"id": shipment_id},
        headers={"Authorization": f"Bearer {seller_token}"},
    )
    assert cancel_after_delivery.status_code == 409

    # 8. Delivered shipment must not count toward partner active_shipments
    async with db_session_factory() as session:
        partner = await session.scalar(
            select(DeliveryPartner).where(
                DeliveryPartner.email == example.DELIVERY_PARTNER["email"]
            )
        )
        assert all(
            s.status not in (ShipmentStatus.delivered, ShipmentStatus.cancelled)
            for s in partner.active_shipments
        )
