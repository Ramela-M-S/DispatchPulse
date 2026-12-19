from typing import Sequence

from sqlmodel import select

from Backend.app.api.schemas.delivery_partner import DeliveryPartnerCreate
from Backend.app.core.exceptions import DeliveryPartnerNotAvailable
from Backend.app.database.models import DeliveryPartner, Location, Shipment, UserRole

from .user import UserService


class DeliveryPartnerService(UserService):
    def __init__(self, session):
        super().__init__(DeliveryPartner, session, role=UserRole.PARTNER)

    async def add(self, delivery_partner: DeliveryPartnerCreate):
        partner: DeliveryPartner = await self._add_user(
            delivery_partner.model_dump(exclude={"serviceable_zip_codes"}),
            "partner",
        )
        for zip_code in delivery_partner.serviceable_zip_codes:
            location = await self.session.get(Location, zip_code)
            partner.servicable_locations.append(
                location if location else Location(zip_code=zip_code)
            )
        return await self._update(partner)

    async def get_partner_by_zipcode(
        self,
        zipcode: int,
        for_update: bool = False,
    ) -> Sequence[DeliveryPartner]:
        stmt = (
            select(DeliveryPartner)
            .join(DeliveryPartner.servicable_locations)
            .where(Location.zip_code == zipcode)
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self.session.scalars(stmt)).all()

    async def assign_shipment(self, shipment: Shipment):
        # Row-level lock prevents two concurrent dispatches from over-assigning capacity
        eligible_partners = await self.get_partner_by_zipcode(
            shipment.destination,
            for_update=True,
        )

        for partner in eligible_partners:
            if partner.current_handling_capacity > 0:
                partner.shipments.append(shipment)
                return partner

        # If no eligible partners found or
        # partners have reached max handling capacity
        raise DeliveryPartnerNotAvailable()

    async def update(self, partner: DeliveryPartner):
        return await self._update(partner)

    async def token(self, email, password) -> str:
        return await self._generate_token(email, password)
