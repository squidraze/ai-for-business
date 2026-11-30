from pydantic import BaseModel


class EskizConnectIn(BaseModel):
    email: str
    password: str
