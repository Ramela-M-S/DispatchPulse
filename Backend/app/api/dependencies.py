from typing import Annotated
from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.core.exceptions import ClientNotAuthorized, InvalidToken
from Backend.app.core.security import (
    oauth2_scheme_admin,
    oauth2_scheme_partner,
    oauth2_scheme_seller,
)
from Backend.app.database.models import Admin, DeliveryPartner, Seller, UserRole
from Backend.app.database.redis import is_jti_blacklisted
from Backend.app.database.session import get_session
from Backend.app.services.admin import AdminService
from Backend.app.services.delivery_partner import DeliveryPartnerService
from Backend.app.services.seller import SellerService
from Backend.app.services.shipment import ShipmentService
from Backend.app.services.shipment_event import ShipmentEventService
from Backend.app.utils import decode_access_token

# Asynchronous database session dep annotation
SessionDep = Annotated[AsyncSession, Depends(get_session)]


# Access token data dep
async def _get_access_token(token: str) -> dict:
    data = decode_access_token(token)

    # Validate the token
    if data is None or await is_jti_blacklisted(data["jti"]):
        raise InvalidToken()

    return data


def _require_role(token_data: dict, expected_role: UserRole) -> None:
    role = token_data.get("role")
    if role is not None and role != expected_role.value:
        raise ClientNotAuthorized()


# Seller access token data
async def get_seller_access_token(
    token: Annotated[str, Depends(oauth2_scheme_seller)],
) -> dict:
    data = await _get_access_token(token)
    _require_role(data, UserRole.SELLER)
    return data


# Delivery partner access token data
async def get_partner_access_token(
    token: Annotated[str, Depends(oauth2_scheme_partner)],
) -> dict:
    data = await _get_access_token(token)
    _require_role(data, UserRole.PARTNER)
    return data


# Admin access token data
async def get_admin_access_token(
    token: Annotated[str, Depends(oauth2_scheme_admin)],
) -> dict:
    data = await _get_access_token(token)
    _require_role(data, UserRole.ADMIN)
    return data


# Logged In Seller
async def get_current_seller(
    token_data: Annotated[dict, Depends(get_seller_access_token)],
    session: SessionDep,
):
    user_id = token_data["user"]["id"]

    seller = await session.get(Seller, UUID(user_id))

    if seller is None:
        raise ClientNotAuthorized()
    return seller


# Logged In Delivery partner
async def get_current_partner(
    token_data: Annotated[dict, Depends(get_partner_access_token)],
    session: SessionDep,
):
    partner = await session.get(
        DeliveryPartner,
        UUID(token_data["user"]["id"]),
    )

    if partner is None:
        raise ClientNotAuthorized()

    return partner


# Logged In Admin
async def get_current_admin(
    token_data: Annotated[dict, Depends(get_admin_access_token)],
    session: SessionDep,
):
    admin = await session.get(
        Admin,
        UUID(token_data["user"]["id"]),
    )

    if admin is None:
        raise ClientNotAuthorized()

    return admin


# Shipment service dep
def get_shipment_service(
    session: SessionDep
):
    return ShipmentService(
        session,
        DeliveryPartnerService(session),
        ShipmentEventService(session),
    )


# Seller service dep
def get_seller_service(session: SessionDep):
    return SellerService(session)


# Delivery partner service dep
def get_delivery_partner_service(session: SessionDep):
    return DeliveryPartnerService(session)


# Admin service dep
def get_admin_service(session: SessionDep):
    return AdminService(session)


# Seller dep annotation
SellerDep = Annotated[
    Seller,
    Depends(get_current_seller),
]

# Delivery partner dep annotation
DeliveryPartnerDep = Annotated[
    DeliveryPartner,
    Depends(get_current_partner),
]

# Admin dep annotation
AdminDep = Annotated[
    Admin,
    Depends(get_current_admin),
]

# Shipment service dep annotation
ShipmentServiceDep = Annotated[
    ShipmentService,
    Depends(get_shipment_service),
]

# Seller service dep annotation
SellerServiceDep = Annotated[
    SellerService,
    Depends(get_seller_service),
]

# Delivery partner service dep annotation
DeliveryPartnerServiceDep = Annotated[
    DeliveryPartnerService,
    Depends(get_delivery_partner_service),
]

# Admin service dep annotation
AdminServiceDep = Annotated[
    AdminService,
    Depends(get_admin_service),
]
