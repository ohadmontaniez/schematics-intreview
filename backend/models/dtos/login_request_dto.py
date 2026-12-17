from typing import Any, cast

from pydantic import ConfigDict, SecretStr
from sqlmodel import Field

from common import NormalizedEmail

from .base_dto import BaseDto


class LoginRequestDto(BaseDto):
    model_config = cast(Any, ConfigDict(extra="forbid", str_strip_whitespace=False))

    email: NormalizedEmail = Field(description="Manager account email address.")
    password: SecretStr = Field(min_length=1, description="Manager account password.")
