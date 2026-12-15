from uuid import UUID
from pydantic import BaseModel, Field


class Query(BaseModel, extra="forbid"):
    subject: str = Field(min_length=1, max_length=200)
    predicate: str = Field(min_length=1, max_length=100)
    object: str | None = Field(default=None, min_length=1, max_length=200)


class Assertion(Query):
    id: UUID
    object: str = Field(min_length=1, max_length=200)
