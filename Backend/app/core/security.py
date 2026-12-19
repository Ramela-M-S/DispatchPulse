from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel


oauth2_scheme_seller = OAuth2PasswordBearer(tokenUrl="/seller/token", scheme_name="Seller")
oauth2_scheme_partner = OAuth2PasswordBearer(tokenUrl="/partner/token", scheme_name="Delivery Partner")
oauth2_scheme_admin = OAuth2PasswordBearer(tokenUrl="/admin/token", scheme_name="Admin")


class TokenData(BaseModel):
    access_token: str
    token_type: str
