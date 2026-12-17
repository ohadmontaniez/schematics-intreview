from collections.abc import AsyncGenerator
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from sqlmodel import col

from cache import CatalogCache, CatalogStreamEvent, catalog_cache
from common import Category
from models import Product, Supplier
from models.dtos import (
    AdminProductSimpleDto,
    EmergencyStatusDto,
    ProductWriteDto,
    SupplierSimpleDto,
)


class CatalogRepository:
    """Data-access layer owning all PostgreSQL queries and CatalogCache operations."""

    def __init__(self, cache: CatalogCache = catalog_cache) -> None:
        self._cache = cache

    # --- Lifecycle & Emergency Mode State ---

    def open(self) -> None:
        self._cache.open()

    def close(self) -> None:
        self._cache.close()

    def refresh_cache(self, db: Session) -> None:
        self._cache.refresh(db)

    @property
    def site_offline(self) -> bool:
        return self._cache.site_offline

    def get_emergency_status(self) -> EmergencyStatusDto:
        return EmergencyStatusDto(site_offline=self._cache.site_offline)

    def terminate_site(self) -> EmergencyStatusDto:
        self._cache.set_site_offline(True)
        return self.get_emergency_status()

    def restore_site(self, db: Session | None = None) -> EmergencyStatusDto:
        if db is not None:
            self._cache.refresh(db)
        self._cache.set_site_offline(False)
        return self.get_emergency_status()

    def reset_emergency_state(self) -> None:
        self._cache.set_site_offline(False)

    # --- Public Storefront Reads (RAM cache, 0 DB queries) ---

    def get_public_products(self, category: Category | None = None) -> tuple[bytes, int]:
        return self._cache.get_products_snapshot(category)

    def get_public_product(self, product_id: int) -> tuple[bytes | None, int]:
        return self._cache.get_product_snapshot(product_id)

    def subscribe_catalog_updates(
        self, keepalive_seconds: float = 20.0
    ) -> AsyncGenerator[CatalogStreamEvent, None]:
        return self._cache.subscribe(keepalive_seconds)

    # --- Admin Cached Fallbacks (used during DB outage) ---

    def list_cached_products(self) -> list[AdminProductSimpleDto]:
        return self._cache.get_admin_products()

    def list_cached_suppliers(self) -> list[SupplierSimpleDto]:
        return self._cache.get_admin_suppliers()

    # --- Admin Supplier Access (PostgreSQL) ---

    def list_suppliers(self, db: Session) -> list[Supplier]:
        return list(
            db.scalars(select(Supplier).order_by(func.lower(col(Supplier.name)).asc())).all()
        )

    def supplier_exists(self, db: Session, supplier_id: int) -> bool:
        return db.get(Supplier, supplier_id) is not None

    def get_or_create_supplier(self, db: Session, name: str) -> Supplier:
        existing = self._find_supplier_by_name(db, name)
        if existing is not None:
            return existing

        supplier = Supplier(name=name)
        db.add(supplier)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = self._find_supplier_by_name(db, name)
            if existing is not None:
                return existing
            raise
        db.refresh(supplier)
        self._cache.refresh(db)
        return supplier

    @staticmethod
    def _find_supplier_by_name(db: Session, name: str) -> Supplier | None:
        return db.scalar(select(Supplier).where(func.lower(col(Supplier.name)) == name.lower()))

    # --- Admin Product Access (PostgreSQL + Cache Refresh) ---

    def list_products(self, db: Session) -> list[Product]:
        return list(
            db.scalars(
                select(Product)
                .options(joinedload(cast(Any, Product.supplier)))
                .order_by(col(Product.id).desc())
            ).all()
        )

    def product_exists(self, db: Session, product_id: int) -> bool:
        return db.get(Product, product_id) is not None

    def create_product(self, db: Session, body: ProductWriteDto) -> Product:
        product = Product(**body.model_dump())
        db.add(product)
        db.commit()
        product_id = product.id
        assert product_id is not None
        db.expire(product)
        self._cache.refresh(db)
        loaded = self._load_product(db, product_id)
        assert loaded is not None
        return loaded

    def update_product(
        self,
        db: Session,
        product_id: int,
        body: ProductWriteDto,
    ) -> Product | None:
        product = db.get(Product, product_id)
        if product is None:
            return None
        for field, value in body.model_dump().items():
            setattr(product, field, value)
        db.commit()
        db.expire(product)
        self._cache.refresh(db)
        return self._load_product(db, product_id)

    def toggle_product_publish(self, db: Session, product_id: int) -> Product | None:
        product = db.get(Product, product_id)
        if product is None:
            return None
        product.is_published = not product.is_published
        db.commit()
        db.expire(product)
        self._cache.refresh(db)
        return self._load_product(db, product_id)

    def delete_product(self, db: Session, product_id: int) -> bool:
        product = db.get(Product, product_id)
        if product is None:
            return False
        db.delete(product)
        db.commit()
        self._cache.refresh(db)
        return True

    @staticmethod
    def _load_product(db: Session, product_id: int) -> Product | None:
        return db.scalar(
            select(Product)
            .options(joinedload(cast(Any, Product.supplier)))
            .where(col(Product.id) == product_id)
        )
