from sqlmodel import Field

from common import Cents, EntityId

from .product_simple_dto import ProductSimpleDto
from .supplier_simple_dto import SupplierSimpleDto


class AdminProductSimpleDto(ProductSimpleDto):
    is_published: bool = Field(description="Whether the product is visible on the storefront.")
    cost_cents: Cents = Field(description="Internal unit cost in US cents.")
    supplier_id: EntityId | None = Field(default=None, description="Assigned supplier identifier.")
    supplier: SupplierSimpleDto | None = Field(default=None, description="Assigned supplier details.")
    private_note: str = Field(default="", description="Internal manager note.")
