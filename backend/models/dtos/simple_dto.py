from typing import Any, cast

from pydantic import ConfigDict
from sqlmodel import SQLModel


class SimpleDto(SQLModel):
    """Base DTO for immutable, ORM-backed API responses."""

    model_config = cast(
        Any,
        ConfigDict(
            from_attributes=True,
            frozen=True,
        ),
    )
