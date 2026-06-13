"""Shared response shapes the frontend Zod-validates. Keep field names stable.

The frontend expects camelCase JSON (e.g. ``pageSize``). We model in snake_case
and emit camelCase via a shared alias generator + ``populate_by_name``.
"""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

T = TypeVar("T")


class CamelModel(BaseModel):
    """Base: snake_case in Python, camelCase on the wire."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
    )


class Money(CamelModel):
    """All money crosses the API boundary as { amount, currency }."""

    amount: float
    currency: str


class Paginated(CamelModel, Generic[T]):
    """Canonical paginated envelope: { items, total, page, pageSize }."""

    items: list[T]
    total: int
    page: int
    page_size: int  # serialized as "pageSize"


class ErrorResponse(CamelModel):
    """Canonical error shape: { code, message, details? }."""

    code: str
    message: str
    details: dict[str, object] | None = None
