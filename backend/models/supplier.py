from typing import ClassVar

from sqlalchemy import String
from sqlmodel import Field

from common import NonEmptyStr, SupplierBase


class Supplier(SupplierBase, table=True):
    __tablename__: ClassVar[str] = "suppliers"  # pyright: ignore[reportIncompatibleVariableOverride]

    id: int | None = Field(default=None, primary_key=True)
    name: NonEmptyStr = Field(
        sa_type=String,
        nullable=False,
        unique=True,
        description="Display name of the supplier.",
    )
