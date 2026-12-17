from sqlmodel import Field

from common import NonEmptyStr, SupplierBase

from .base_dto import BaseDto


class SupplierWriteDto(BaseDto, SupplierBase):
    name: NonEmptyStr = Field(max_length=255, description="Unique supplier name.")
