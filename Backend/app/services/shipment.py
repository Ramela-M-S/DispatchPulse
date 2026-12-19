from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from Backend.app.api.schemas.shipment import ShipmentCreate, ShipmentUpdate
from Backend.app.core.exceptions import (
    ClientNotAuthorized,
    DuplicateRequest,
    EntityNotFound,
    InvalidStateTransition,
    InvalidToken,
)
from Backend.app.database.models import (
    ALLOWED_STATUS_TRANSITIONS,
    DeliveryPartner,
    Review,
    Seller,
    Shipment,
    ShipmentStatus,
    TagName,
)
from Backend.app.database.redis import (
    acquire_dispatch_lock,
    delete_shipment_verification_code,
    get_shipment_verification_code,
    release_dispatch_lock,
)
from Backend.app.services.shipment_event import ShipmentEventService
from Backend.app.utils import decode_url_safe_token

from .base import BaseService
from .delivery_partner import DeliveryPartnerService


class ShipmentService(BaseService):
    def __init__(
        self,
        session: AsyncSession,
        partner_service: DeliveryPartnerService,
        event_service: ShipmentEventService,
    ):
        super().__init__(Shipment, session)
        self.partner_service = partner_service
        self.event_service = event_service

    # Get a shipment by id
    async def get(self, id: UUID) -> Shipment | None:
        shipment = await self._get(id)
        if not shipment:
            raise EntityNotFound()
        return shipment

    # Look up an existing shipment created with the same idempotency key
    async def _get_by_idempotency_key(
        self,
        seller_id: UUID,
        idempotency_key: str,
    ) -> Shipment | None:
        return await self.session.scalar(
            select(Shipment).where(
                Shipment.seller_id == seller_id,
                Shipment.idempotency_key == idempotency_key,
            )
        )

    # Atomically transition shipment status using a conditional UPDATE (compare-and-swap)
    async def _atomic_status_transition(
        self,
        shipment_id: UUID,
        new_status: ShipmentStatus,
        *,
        seller_id: UUID | None = None,
        delivery_partner_id: UUID | None = None,
    ) -> None:
        allowed_sources = [
            current
            for current, targets in ALLOWED_STATUS_TRANSITIONS.items()
            if new_status in targets
        ]
        if not allowed_sources:
            raise InvalidStateTransition()

        conditions = [
            Shipment.id == shipment_id,
            Shipment.status.in_(allowed_sources),
        ]
        if seller_id is not None:
            conditions.append(Shipment.seller_id == seller_id)
        if delivery_partner_id is not None:
            conditions.append(Shipment.delivery_partner_id == delivery_partner_id)

        result = await self.session.execute(
            update(Shipment)
            .where(*conditions)
            .values(status=new_status)
        )
        if result.rowcount == 0:
            await self.session.rollback()
            raise InvalidStateTransition()

    # Add a new shipment (idempotent when idempotency_key is provided)
    async def add(
        self,
        shipment_create: ShipmentCreate,
        seller: Seller,
        idempotency_key: str | None = None,
    ) -> Shipment:
        lock_key: str | None = None
        lock_token: str | None = None

        if idempotency_key:
            lock_key = f"{seller.id}:{idempotency_key}"
            lock_token = str(uuid4())
            acquired = await acquire_dispatch_lock(lock_key, lock_token)
            if not acquired:
                raise DuplicateRequest()

        try:
            # Sequential retry: return the already-created shipment instead of duplicating
            if idempotency_key:
                existing = await self._get_by_idempotency_key(seller.id, idempotency_key)
                if existing is not None:
                    return existing

            new_shipment = Shipment(
                **shipment_create.model_dump(),
                status=ShipmentStatus.placed,
                estimated_delivery=datetime.now() + timedelta(days=3),
                seller_id=seller.id,
                idempotency_key=idempotency_key,
            )

            # Assign delivery partner with row-level lock inside the same transaction
            partner = await self.partner_service.assign_shipment(new_shipment)
            new_shipment.delivery_partner_id = partner.id

            self.session.add(new_shipment)
            await self.session.flush()

            await self.event_service.add(
                shipment=new_shipment,
                location=seller.zip_code,
                status=ShipmentStatus.placed,
                description=f"assigned to {partner.name}",
                commit=False,
                notify=False,
            )

            try:
                await self.session.commit()
            except IntegrityError:
                await self.session.rollback()
                if idempotency_key:
                    existing = await self._get_by_idempotency_key(
                        seller.id,
                        idempotency_key,
                    )
                    if existing is not None:
                        return existing
                raise

            await self.session.refresh(new_shipment)
            # Only emit notifications after the database transaction commits
            await self.event_service._notify(new_shipment, ShipmentStatus.placed)
            return new_shipment
        finally:
            if lock_key and lock_token:
                await release_dispatch_lock(lock_key, lock_token)

    # Update an existing shipment
    async def update(
        self,
        id: UUID,
        shipment_update: ShipmentUpdate,
        partner: DeliveryPartner,
    ) -> Shipment:
        # Validate logged in partner with assigned partner
        shipment = await self.get(id)

        if shipment.delivery_partner_id != partner.id:
            raise ClientNotAuthorized()

        if shipment_update.status == ShipmentStatus.delivered:
            code = await get_shipment_verification_code(shipment.id)
            if (
                not code
                or not shipment_update.verification_code
                or str(code).strip() != str(shipment_update.verification_code).strip()
            ):
                raise ClientNotAuthorized()

        update_data = shipment_update.model_dump(
            exclude_none=True,
            exclude=["verification_code"],
        )

        if shipment_update.estimated_delivery:
            shipment.estimated_delivery = shipment_update.estimated_delivery

        status_changed = shipment_update.status is not None
        if status_changed:
            await self._atomic_status_transition(
                shipment.id,
                shipment_update.status,
                delivery_partner_id=partner.id,
            )

        should_add_event = len(update_data) > 1 or not shipment_update.estimated_delivery
        if should_add_event:
            event_status = shipment_update.status or shipment.status
            await self.event_service.add(
                shipment=shipment,
                location=shipment_update.location,
                status=event_status,
                description=shipment_update.description,
                commit=False,
                notify=False,
            )

        await self.session.commit()
        await self.session.refresh(shipment)

        if shipment_update.status == ShipmentStatus.delivered:
            await delete_shipment_verification_code(shipment.id)

        if should_add_event and shipment_update.status is not None:
            await self.event_service._notify(shipment, shipment_update.status)

        return shipment
    
    async def add_tag(self, id: UUID, tag_name: TagName, seller: Seller | None = None):
        shipment = await self.get(id)
        if seller is not None and shipment.seller_id != seller.id:
            raise ClientNotAuthorized()
        shipment.tags.append(await tag_name.tag(self.session))

        return await self._update(shipment)
    
    async def remove_tag(self, id: UUID, tag_name: TagName, seller: Seller | None = None):
        shipment = await self.get(id)
        if seller is not None and shipment.seller_id != seller.id:
            raise ClientNotAuthorized()

        try:
            shipment.tags.remove(await tag_name.tag(self.session))
        except ValueError:
            raise EntityNotFound()

        return await self._update(shipment)

    async def rate(self, token: str, rating: int, comment: str):
        token_data = decode_url_safe_token(token)

        if not token_data:
            raise InvalidToken()

        shipment = await self.get(UUID(token_data["id"]))

        new_review = Review(
            rating=rating,
            comment=comment if comment else None,
            shipment_id=shipment.id,
        )

        self.session.add(new_review)
        await self.session.commit()

    
    async def cancel(self, id: UUID, seller: Seller) -> Shipment:
        # Validate the seller
        shipment = await self.get(id)

        if shipment.seller_id != seller.id:
            raise ClientNotAuthorized()

        await self._atomic_status_transition(
            shipment.id,
            ShipmentStatus.cancelled,
            seller_id=seller.id,
        )

        await self.event_service.add(
            shipment=shipment,
            status=ShipmentStatus.cancelled,
            commit=False,
            notify=False,
        )

        await self.session.commit()
        await self.session.refresh(shipment)
        await self.event_service._notify(shipment, ShipmentStatus.cancelled)
        return shipment

    # Delete a shipment
    async def delete(self, id: UUID) -> None:
        await self._delete(await self.get(id))
