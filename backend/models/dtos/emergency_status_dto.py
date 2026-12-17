from sqlmodel import Field

from .simple_dto import SimpleDto


class EmergencyStatusDto(SimpleDto):
    site_offline: bool = Field(
        description="Whether the public storefront has been terminated into Site Offline mode.",
    )
