import time
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr

from Backend.app.api.schemas.delivery_partner import DeliveryPartnerRead
from Backend.app.api.schemas.seller import SellerRead
from Backend.app.api.schemas.shipment import ShipmentRead
from Backend.app.api.tag import APITag
from Backend.app.core.security import TokenData
from Backend.app.database.redis import add_jti_to_blacklist

from ..dependencies import AdminDep, AdminServiceDep, get_admin_access_token

router = APIRouter(prefix="/admin", tags=[APITag.ADMIN])


class AdminRead(BaseModel):
    name: str
    email: EmailStr


### Login an admin
@router.post("/token", response_model=TokenData)
async def login_admin(
    request_form: Annotated[OAuth2PasswordRequestForm, Depends()],
    service: AdminServiceDep,
):
    token = await service.token(request_form.username, request_form.password)
    return {
        "access_token": token,
        "token_type": "jwt",
    }


### Get current admin profile
@router.get("/me", response_model=AdminRead)
async def get_admin_profile(admin: AdminDep):
    return admin


### List all shipments (admin oversight)
@router.get("/shipments", response_model=list[ShipmentRead])
async def list_all_shipments(admin: AdminDep, service: AdminServiceDep):
    return await service.list_shipments()


### List all delivery partners (admin oversight)
@router.get("/partners", response_model=list[DeliveryPartnerRead])
async def list_all_partners(admin: AdminDep, service: AdminServiceDep):
    return await service.list_partners()


### List all sellers (admin oversight)
@router.get("/sellers", response_model=list[SellerRead])
async def list_all_sellers(admin: AdminDep, service: AdminServiceDep):
    return await service.list_sellers()


### Logout admin (blacklists JWT until expiry)
@router.get("/logout")
async def logout_admin(
    token_data: Annotated[dict, Depends(get_admin_access_token)],
):
    remaining_ttl = max(1, int(token_data["exp"] - time.time()))
    await add_jti_to_blacklist(token_data["jti"], ttl=remaining_ttl)
    return {"detail": "Successfully logged out"}
