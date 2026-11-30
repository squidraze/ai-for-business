from pydantic import BaseModel


class MoySkladConnectIn(BaseModel):
    token: str
