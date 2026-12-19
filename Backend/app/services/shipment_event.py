from random import randint

from Backend.app.config import app_settings
from Backend.app.database.models import Shipment, ShipmentEvent, ShipmentStatus
from Backend.app.database.redis import add_shipment_verification_code
from Backend.app.services.base import BaseService
from Backend.app.utils import generate_url_safe_token
from Backend.app.worker.tasks import send_email_with_template, send_sms


class ShipmentEventService(BaseService):
    def __init__(self, session):
        super().__init__(ShipmentEvent, session)

    async def add(
        self,
        shipment: Shipment,
        location: int = None,
        status: ShipmentStatus = ShipmentStatus.placed,
        description: str = None,
        commit: bool = True,
        notify: bool = True,
    ) -> ShipmentEvent:
        location = location if location is not None else shipment.destination

        new_event = ShipmentEvent(
            location=location,
            status=status,
            description=description
            if description
            else self._generate_description(
                status,
                location,
            ),
            shipment_id=shipment.id,
        )

        if commit:
            saved_event = await self._add(new_event)
        else:
            self.session.add(new_event)
            saved_event = new_event

        if notify:
            await self._notify(shipment, status)

        return saved_event

    async def get_latest_event(self, shipment: Shipment):
        timeline = shipment.timeline
        timeline.sort(key=lambda event: event.created_at)
        if not timeline:
            return None
        return timeline[-1]

    def _generate_description(self, status: ShipmentStatus, location: int):
        match status:
            case ShipmentStatus.placed:
                return "assigned delivery partner"
            case ShipmentStatus.out_for_delivery:
                return "shipment out for delivery"
            case ShipmentStatus.delivered:
                return "successfully delivered"
            case ShipmentStatus.cancelled:
                return "cancelled by seller"
            case _:  # and ShipmentStatus.in_transit
                return f"scanned at {location}"

    async def _notify(self, shipment: Shipment, status: ShipmentStatus):
        
        if status == ShipmentStatus.in_transit:
            return

        subject: str
        context = {"tracking_url":f"http://{app_settings.APP_DOMAIN}/shipment/track?id={shipment.id}"}
        template_name: str = "email.html"

        match status:
            case ShipmentStatus.placed:
                subject="Your Order is Placed 🚛"
                context["id"] = shipment.id
                context["seller"] = shipment.seller.name
                context["partner"] = shipment.delivery_partner.name
                context["status_text"]="PLACED"

            case ShipmentStatus.out_for_delivery:
                subject="Your Order is Arriving Soon 🛵"
                context["id"] = shipment.id
                context["seller"] = shipment.seller.name
                context["partner"] = shipment.delivery_partner.name
                context["status_text"] = "OUT FOR DELIVERY"

                code = randint(100_000, 999_999)
                await add_shipment_verification_code(shipment.id, code)

                if shipment.client_contact_phone:
                    send_sms.delay(
                        to=shipment.client_contact_phone,
                        body=f"Your order is arriving soon! Share the {code} code with your "
                        "delivery executive to receive your package."
                    )
                else:
                    context["verification_code"] = code


            case ShipmentStatus.delivered:
                subject = "Your Order is Delivered ✅"
                context["id"] = shipment.id
                context["seller"] = shipment.seller.name
                context["partner"] = shipment.delivery_partner.name
                context["status_text"] = "DELIVERED"
                token = generate_url_safe_token({"id": str(shipment.id)})
                context["review_url"] = f"http://{app_settings.APP_DOMAIN}/shipment/review?token={token}"


            case ShipmentStatus.cancelled:
                subject = "Your Order is Cancelled ❌"
                context["id"] = shipment.id
                context["seller"] = shipment.seller.name
                context["partner"] = shipment.delivery_partner.name
                context["status_text"] = "CANCELLED"


        send_email_with_template.delay(
            recipients=[shipment.client_contact_email],
            subject=subject,
            context=context,
            template_name=template_name,
        )
