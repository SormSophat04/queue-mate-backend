from __future__ import annotations

from math import ceil
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class PaginationMeta(BaseModel):
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    total: int = Field(ge=0)
    total_pages: int = Field(ge=0)


class APIResponse[T](BaseModel):
    success: bool = True
    message: str = "Operation completed successfully"
    data: T | None = None
    meta: PaginationMeta | dict[str, Any] | None = None


class ErrorDetail(BaseModel):
    code: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    success: bool = False
    message: str
    error: ErrorDetail


def ok(
    data: Any = None,
    message: str = "Operation completed successfully",
    meta: PaginationMeta | dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "success": True,
        "message": message,
        "data": data,
        "meta": meta.model_dump() if isinstance(meta, BaseModel) else meta,
    }


def make_pagination_meta(page: int, page_size: int, total: int) -> PaginationMeta:
    total_pages = ceil(total / page_size) if total > 0 else 0
    return PaginationMeta(page=page, page_size=page_size, total=total, total_pages=total_pages)
