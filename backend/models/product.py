from datetime import datetime
from typing import TYPE_CHECKING, ClassVar, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, Integer, Text, func
from sqlmodel import Field, Relationship

from common import Category, Cents, ProductBase

if TYPE_CHECKING:
    from .supplier import Supplier

_CATEGORY_CHECK = ", ".join(f"'{category.value}'" for category in Category)


class Product(ProductBase, table=True):
    __tablename__: ClassVar[str] = "products"  # pyright: ignore[reportIncompatibleVariableOverride]
    __table_args__ = (
        CheckConstraint(f"category IN ({_CATEGORY_CHECK})", name="ck_products_category"),
    )

    id: int | None = Field(default=None, primary_key=True)
    is_published: bool = Field(default=False, nullable=False)
    cost_cents: Cents = Field(default=0, sa_type=Integer, nullable=False)
    supplier_id: int | None = Field(default=None, foreign_key="suppliers.id", nullable=True)
    supplier: Optional["Supplier"] = Relationship()
    private_note: str = Field(default="", sa_type=Text, nullable=False)
    updated_at: datetime | None = Field(
        default=None,
        sa_column=Column(
            DateTime(timezone=True),
            server_default=func.now(),
            onupdate=func.now(),
            nullable=False,
        ),
    )
