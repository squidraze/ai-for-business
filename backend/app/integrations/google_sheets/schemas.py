from pydantic import BaseModel


class AuthUrlOut(BaseModel):
    url: str


class AccountOut(BaseModel):
    email: str | None = None
