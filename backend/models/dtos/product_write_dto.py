from sqlmodel import Field

from common import Cents, EntityId, NonEmptyStr, ProductBase, TrimmedStr

from .base_dto import BaseDto


class ProductWriteDto(BaseDto, ProductBase):
    name: NonEmptyStr = Field(max_length=255, description="Customer-facing product title.")
    is_published: bool = Field(
        default=False,
        description="Whether the product is visible on the storefront.",
    )
    cost_cents: Cents = Field(default=0, description="Internal unit cost in US cents.")
    supplier_id: EntityId | None = Field(default=None, description="Optional supplier identifier.")
    private_note: TrimmedStr = Field(default="", description="Internal manager note.")
