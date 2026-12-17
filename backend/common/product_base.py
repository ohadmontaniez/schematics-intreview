from sqlalchemy import Integer, String, Text
from sqlmodel import Field, SQLModel

from .category import Category
from .types import Cents, HttpUrlStr, NonEmptyStr


class ProductBase(SQLModel):
    """Shared core product fields common to the Product DB model and product DTOs."""

    name: NonEmptyStr = Field(sa_type=String, description="Customer-facing product title.")
    description: NonEmptyStr = Field(sa_type=Text, description="Storefront product description.")
    category: Category = Field(sa_type=String, description="Product catalog category.")
    price_cents: Cents = Field(sa_type=Integer, description="Retail price in US cents.")
    photo_url: HttpUrlStr = Field(sa_type=String, description="Public HTTP(S) product photo URL.")
