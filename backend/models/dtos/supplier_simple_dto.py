from sqlmodel import Field

from common import EntityId, SupplierBase

from .simple_dto import SimpleDto


class SupplierSimpleDto(SimpleDto, SupplierBase):
    id: EntityId = Field(description="Unique supplier identifier.")
