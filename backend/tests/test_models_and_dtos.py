import pytest
from pydantic import ValidationError
from sqlalchemy import DateTime, Integer, String, Text
from sqlmodel import SQLModel

from tests.conftest import DEFAULT_PRODUCT_PAYLOAD


def test_sqlmodel_table_schema_matches_postgres_contract() -> None:
    """System | Models & DTOs | DB tables match Postgres rules | Catches schema drift before queries fail"""
    from common import Category, ProductBase, SupplierBase
    from models import Product, Supplier

    assert issubclass(Product, SQLModel) and issubclass(Product, ProductBase)
    assert issubclass(Supplier, SQLModel) and issubclass(Supplier, SupplierBase)
    assert Product.__tablename__ == "products"
    assert Supplier.__tablename__ == "suppliers"

    product_table = SQLModel.metadata.tables["products"]
    product_cols = product_table.columns
    assert isinstance(product_cols["name"].type, String)
    assert isinstance(product_cols["description"].type, Text)
    assert isinstance(product_cols["category"].type, String)
    assert not hasattr(product_cols["category"].type, "enums")
    assert isinstance(product_cols["price_cents"].type, Integer)
    assert isinstance(product_cols["cost_cents"].type, Integer)
    assert product_cols["supplier_id"].nullable is True
    updated_at_type = product_cols["updated_at"].type
    assert isinstance(updated_at_type, DateTime) and updated_at_type.timezone is True
    assert product_cols["updated_at"].server_default is not None
    assert product_cols["updated_at"].onupdate is not None

    check_names = {c.name for c in product_table.constraints}
    assert "ck_products_category" in check_names
    assert {c.value for c in Category} == {"beans", "gear", "gifts"}

    supplier_cols = SQLModel.metadata.tables["suppliers"].columns
    assert isinstance(supplier_cols["name"].type, String)
    assert supplier_cols["name"].nullable is False
    assert supplier_cols["name"].unique is True


def test_dto_validation_and_immutability_contracts() -> None:
    """System | Models & DTOs | Rejects extra fields & locks reads | Prevents silent typos & data mutation"""
    from models.dtos import (
        LoginRequestDto,
        ProductWriteDto,
        SupplierSimpleDto,
        SupplierWriteDto,
    )

    with pytest.raises(ValidationError):
        ProductWriteDto.model_validate({**DEFAULT_PRODUCT_PAYLOAD, "unexpected_field": "nope"})

    with pytest.raises(ValidationError):
        SupplierWriteDto.model_validate({"name": "Acme", "extra": "nope"})

    trimmed = SupplierWriteDto(name="  Highland Roasters  ")
    assert trimmed.name == "Highland Roasters"

    login = LoginRequestDto.model_validate(
        {"email": "  Admin@CornerRoast.com ", "password": "  secret  "}
    )
    assert login.email == "admin@cornerroast.com"
    assert login.password.get_secret_value() == "  secret  "

    supplier_dto = SupplierSimpleDto(id=1, name="Highland Roasters")
    with pytest.raises(ValidationError):
        supplier_dto.name = "Mutated"
