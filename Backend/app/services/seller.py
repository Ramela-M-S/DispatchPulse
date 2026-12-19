from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.api.schemas.seller import SellerCreate
from Backend.app.database.models import Seller, UserRole

from .user import UserService


class SellerService(UserService):
    def __init__(self, session: AsyncSession):
        super().__init__(Seller, session, role=UserRole.SELLER)

    async def add(self, seller_create: SellerCreate) -> Seller:
        return await self._add_user(
            seller_create.model_dump(),
            "seller"
        )

    async def token(self, email, password) -> str:
        return await self._generate_token(email, password)
