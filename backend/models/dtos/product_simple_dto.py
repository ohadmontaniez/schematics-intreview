from pydantic import AwareDatetime
from sqlmodel import Field

from common import EntityId, ProductBase

from .simple_dto import SimpleDto


class ProductSimpleDto(SimpleDto, ProductBase):
    id: EntityId = Field(description="Unique product identifier.")
    updated_at: AwareDatetime = Field(description="Last modification timestamp (UTC).")
