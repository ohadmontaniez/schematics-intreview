from pydantic import Field

from .simple_dto import SimpleDto


class AuthStatusDto(SimpleDto):
    authenticated: bool = Field(
        description="Whether the current manager session is authenticated.",
    )
