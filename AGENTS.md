# Corner Roast — Project Rules

## SQLModel Database Models (`backend/models/`)

- All persisted database table models (`Product`, `Supplier`) MUST use **SQLModel** (`SQLModel(..., table=True)`) with Pydantic-style `Field(...)` and `Relationship(...)` declarations instead of raw SQLAlchemy `DeclarativeBase` / `Mapped` / `mapped_column`.
- Extend shared `SQLModel` base classes from `backend/common/` (`ProductBase`, `SupplierBase`) so shared field definitions and validation stay in one place across DB table models and DTOs.
- Keep one model class per file and re-export persisted DB models from `backend/models/__init__.py`.
- Explicitly set `sa_type` on `StrEnum` and constrained `Annotated` columns (e.g., `sa_type=String`, `sa_type=Text`, `sa_type=Integer`) so PostgreSQL column types stay deterministic and avoid implicit native `ENUM` drift.

## API DTOs (`backend/models/dtos/`)

- Store all API request and response DTOs in `backend/models/dtos/`, using one DTO class per file and re-exporting them from `backend/models/dtos/__init__.py`.
- Any model representing input data received at an API endpoint (e.g., `body: ProductWriteDto`, `body: SupplierWriteDto`, `body: LoginRequestDto`) MUST use the `Dto` suffix and extend `BaseDto` (`backend/models/dtos/base_dto.py`) so strict validation defaults (`extra="forbid"`, `str_strip_whitespace=True`) apply consistently unless a specific DTO intentionally overrides them (for example, `LoginRequestDto` keeps `str_strip_whitespace=False` for passwords).
- Perform all input validation in the DTO using Pydantic/SQLModel (`Field(...)`, constrained/annotated types, `ConfigDict`, and field/model validators) wherever possible rather than duplicating input validation in route handlers. Keep route handlers focused on database/business checks (such as foreign-key existence or credential verification).
- Response/read DTOs for database entities MUST extend `SimpleDto` (`backend/models/dtos/simple_dto.py`, with `from_attributes=True, frozen=True`) and use the `SimpleDto` suffix (`ProductSimpleDto`, `AdminProductSimpleDto`, `SupplierSimpleDto`). Non-entity response DTOs extend `SimpleDto` with the `Dto` suffix (`AuthStatusDto`).

## Directory Separation

- `backend/models/`: Persisted SQLModel database table models ONLY (`Product`, `Supplier`) plus the `dtos/` subpackage.
- `backend/models/dtos/`: All API DTOs (`BaseDto`, `SimpleDto`, `*WriteDto`, `*SimpleDto`, `*Dto`).
- `backend/common/`: Shared non-model definitions — domain enums (`Category`), constrained Pydantic types (`types.py`), and shared `SQLModel` base field classes (`ProductBase`, `SupplierBase`). Never name this directory `types/` so it does not shadow Python's standard library `types` module.
