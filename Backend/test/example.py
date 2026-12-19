from sqlalchemy.ext.asyncio import AsyncSession

try:
    from Backend.app.database.models import Admin, DeliveryPartner, Location, Seller
    from Backend.app.services.user import password_context
except ImportError:
    from app.database.models import Admin, DeliveryPartner, Location, Seller
    from app.services.user import password_context

ADMIN = {
    "name": "OpsAdmin",
    "email": "admin@dispatchpulse.internal",
    "password": "adminsecret",
}
SELLER = {
    "name": "RainForest",
    "email": "rainforest@xmailg.one",
    "password": "lovetrees",
    "address": "123 Market St",
    "zip_code": 11001,
}
DELIVERY_PARTNER = {
    "name": "PHL",
    "email": "phl@xmailg.one",
    "password": "tough",
    "max_handling_capacity": 2,
    "serviceable_zip_codes": [11001, 11002, 11003, 11004, 11005],
}
SHIPMENT = {
    "content": "Electronics Package",
    "weight": 1.25,
    "destination": 11004,
    "client_contact_email": "customer@dispatchpulse.internal",
}


async def create_test_data(session: AsyncSession):
    session.add(
        Admin(
            **ADMIN,
            email_verified=True,
            password_hash=password_context.hash(ADMIN["password"]),
        )
    )
    session.add(
        Seller(
            **SELLER,
            email_verified=True,
            password_hash=password_context.hash(SELLER["password"]),
        )
    )
    partner_data = {
        k: v for k, v in DELIVERY_PARTNER.items() if k != "serviceable_zip_codes"
    }
    session.add(
        DeliveryPartner(
            **partner_data,
            email_verified=True,
            password_hash=password_context.hash(DELIVERY_PARTNER["password"]),
            servicable_locations=[
                Location(zip_code=zip_code)
                for zip_code in DELIVERY_PARTNER["serviceable_zip_codes"]
            ],
        )
    )

    await session.commit()
