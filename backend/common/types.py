from typing import Annotated

from annotated_types import Ge, Le
from pydantic import (
    AfterValidator,
    AnyHttpUrl,
    PositiveInt,
    StringConstraints,
    TypeAdapter,
)

_HTTP_URL_ADAPTER = TypeAdapter(AnyHttpUrl)


def _validate_http_url(value: str) -> str:
    _HTTP_URL_ADAPTER.validate_python(value)
    return value


MAX_INT32 = 2_147_483_647

EntityId = PositiveInt
Cents = Annotated[int, Ge(0), Le(MAX_INT32)]
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
TrimmedStr = Annotated[str, StringConstraints(strip_whitespace=True)]
NormalizedEmail = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, min_length=1),
]
HttpUrlStr = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
    AfterValidator(_validate_http_url),
]
