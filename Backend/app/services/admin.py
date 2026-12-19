from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from Backend.app.database.models import Admin, DeliveryPartner, Seller, Shipment, UserRole

from .user import UserService


class AdminService(UserService):
    def __init__(self, session: AsyncSession):
        super().__init__(Admin, session, role=UserRole.ADMIN)

    async def token(self, email: str, password: str) -> str:
        return await self._generate_token(email, password)

    async def list_shipments(self) -> list[Shipment]:
        return list((await self.session.scalars(select(Shipment))).all())

    async def list_partners(self) -> list[DeliveryPartner]:
        return list((await self.session.scalars(select(DeliveryPartner))).all())

    async def list_sellers(self) -> list[Seller]:
        return list((await self.session.scalars(select(Seller))).all())
