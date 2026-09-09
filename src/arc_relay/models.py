"""The versioned, bounded MCP result contract."""

from pydantic import BaseModel, Field


class Summary(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,79}$")
    revision: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=300)
    project: str = Field(max_length=100)
    saved_at: str


class Receipt(Summary):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Document(Receipt):
    markdown: str


class Listing(BaseModel):
    schema_version: int = 1
    items: list[Summary]
    total: int = Field(ge=0)
    next_offset: int | None
