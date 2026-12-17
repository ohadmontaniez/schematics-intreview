from typing import Any, cast

from pydantic import ConfigDict
from sqlmodel import SQLModel


class BaseDto(SQLModel):
    """Base DTO for validated API request payloads."""

    model_config = cast(
        Any,
        ConfigDict(
            extra="forbid",
            str_strip_whitespace=True,
        ),
    )
