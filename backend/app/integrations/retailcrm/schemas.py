from pydantic import BaseModel, Field


class RetailcrmConnectIn(BaseModel):
    url: str = Field(max_length=300)
    api_key: str = Field(max_length=200)


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
