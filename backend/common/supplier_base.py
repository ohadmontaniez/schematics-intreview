from sqlalchemy import String
from sqlmodel import Field, SQLModel

from .types import NonEmptyStr


class SupplierBase(SQLModel):
    """Shared core supplier field common to the Supplier DB model and supplier DTOs."""

    name: NonEmptyStr = Field(sa_type=String, description="Display name of the supplier.")
