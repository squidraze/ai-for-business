from pydantic import BaseModel


class BillzConnectIn(BaseModel):
    secret_key: str
