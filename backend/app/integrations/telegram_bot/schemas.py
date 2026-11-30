from pydantic import BaseModel


class SendMessageIn(BaseModel):
    text: str = ""
    reply_to_id: int | None = None
