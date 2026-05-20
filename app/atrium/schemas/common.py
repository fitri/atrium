from pydantic import BaseModel, Field
from typing import Generic, TypeVar, Any

T = TypeVar("T")


class Pagination(BaseModel):
    cursor: str | None = None
    has_more: bool = False
    count: int = 0


class DataResponse(BaseModel, Generic[T]):
    data: T


class ListResponse(BaseModel, Generic[T]):
    data: list[T]
    pagination: Pagination


class ErrorResponse(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    trace_id: str = ""
