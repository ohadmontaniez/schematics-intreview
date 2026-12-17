import asyncio
import weakref
from collections.abc import AsyncGenerator
from contextlib import suppress
from dataclasses import dataclass
from threading import Lock
from typing import Any, Literal, cast

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload
from sqlmodel import col

from common import Category
from models import Product, Supplier
from models.dtos import AdminProductSimpleDto, ProductSimpleDto, SupplierSimpleDto

_LIST_ADAPTER = TypeAdapter(list[ProductSimpleDto])


@dataclass(frozen=True)
class CatalogStreamEvent:
    """Single SSE notification emitted by CatalogCache.subscribe."""

    kind: Literal["catalog", "status", "keepalive"]
    version: int | None = None
    offline: bool | None = None


@dataclass(frozen=True)
class CatalogSnapshot:
    """Immutable, pre-serialized JSON view of all published products."""

    all_json: bytes
    by_category_json: dict[Category, bytes]
    by_id_json: dict[int, bytes]
    version: int = 0

    @classmethod
    def empty(cls) -> "CatalogSnapshot":
        return cls(
            all_json=b"[]",
            by_category_json={cat: b"[]" for cat in Category},
            by_id_json={},
            version=0,
        )

    @classmethod
    def from_products(cls, items: list[ProductSimpleDto], version: int) -> "CatalogSnapshot":
        by_category: dict[Category, list[ProductSimpleDto]] = {cat: [] for cat in Category}
        by_id_json: dict[int, bytes] = {}
        for item in items:
            by_category[item.category].append(item)
            by_id_json[item.id] = item.model_dump_json().encode("utf-8")
        return cls(
            all_json=_LIST_ADAPTER.dump_json(items),
            by_category_json={
                cat: _LIST_ADAPTER.dump_json(group) for cat, group in by_category.items()
            },
            by_id_json=by_id_json,
            version=version,
        )

    def products_json(self, category: Category | None = None) -> bytes:
        return self.all_json if category is None else self.by_category_json[category]


class CatalogCache:
    """Lock-free RAM catalog cache with serialized refreshes, site-offline state, and SSE wakeups."""

    def __init__(self) -> None:
        self._write_lock = Lock()
        self._state_lock = Lock()
        self._snapshot = CatalogSnapshot.empty()
        self._admin_products: list[AdminProductSimpleDto] = []
        self._admin_suppliers: list[SupplierSimpleDto] = []
        self._site_offline = False
        self._status_seq = 0
        self._loop_events: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Event
        ] = weakref.WeakKeyDictionary()
        self._active_streams = 0
        self._closed = False

    @property
    def version(self) -> int:
        return self._snapshot.version

    @property
    def site_offline(self) -> bool:
        return self._site_offline

    @property
    def subscriber_count(self) -> int:
        with self._state_lock:
            return self._active_streams

    def open(self) -> None:
        with self._state_lock:
            self._closed = False

    def close(self) -> None:
        with self._state_lock:
            self._closed = True
            pending = self._pop_waiters_locked()
        self._signal(pending)

    def set_site_offline(self, offline: bool) -> None:
        with self._state_lock:
            if self._site_offline == offline:
                return
            self._site_offline = offline
            self._status_seq += 1
            pending = self._pop_waiters_locked()
        self._signal(pending)

    def refresh(self, db: Session) -> None:
        with self._write_lock:
            all_rows = db.scalars(
                select(Product)
                .options(joinedload(cast(Any, Product.supplier)))
                .order_by(col(Product.id).asc())
            ).all()
            supplier_rows = db.scalars(
                select(Supplier).order_by(func.lower(col(Supplier.name)).asc())
            ).all()

            admin_products = [
                AdminProductSimpleDto.model_validate(row) for row in reversed(all_rows)
            ]
            admin_suppliers = [SupplierSimpleDto.model_validate(row) for row in supplier_rows]
            public_items = [
                ProductSimpleDto.model_validate(row) for row in all_rows if row.is_published
            ]
            next_snapshot = CatalogSnapshot.from_products(
                public_items,
                version=self._snapshot.version + 1,
            )

            pending: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
            with self._state_lock:
                self._admin_products = admin_products
                self._admin_suppliers = admin_suppliers
                if next_snapshot.all_json != self._snapshot.all_json:
                    self._snapshot = next_snapshot
                    pending = self._pop_waiters_locked()

        if pending:
            self._signal(pending)

    def get_products_snapshot(self, category: Category | None = None) -> tuple[bytes, int]:
        snap = self._snapshot
        return snap.products_json(category), snap.version

    def get_product_snapshot(self, product_id: int) -> tuple[bytes | None, int]:
        snap = self._snapshot
        return snap.by_id_json.get(product_id), snap.version

    def get_admin_products(self) -> list[AdminProductSimpleDto]:
        with self._state_lock:
            return list(self._admin_products)

    def get_admin_suppliers(self) -> list[SupplierSimpleDto]:
        with self._state_lock:
            return list(self._admin_suppliers)

    async def subscribe(
        self, keepalive_seconds: float = 20.0
    ) -> AsyncGenerator[CatalogStreamEvent, None]:
        """Yield initial catalog version (and offline status if set), then live updates."""
        loop = asyncio.get_running_loop()
        with self._state_lock:
            self._active_streams += 1
            last_version = self._snapshot.version
            last_status_seq = self._status_seq
            initially_offline = self._site_offline
        try:
            yield CatalogStreamEvent(kind="catalog", version=last_version)
            if initially_offline:
                yield CatalogStreamEvent(kind="status", offline=True)

            while True:
                event = self._arm_waiter(loop, last_version, last_status_seq)
                if event is None:
                    if self._closed:
                        return
                    changes, last_version, last_status_seq = self._collect_changes(
                        last_version, last_status_seq
                    )
                    for item in changes:
                        yield item
                    continue

                try:
                    await asyncio.wait_for(event.wait(), timeout=keepalive_seconds)
                except TimeoutError:
                    yield CatalogStreamEvent(kind="keepalive")
                    continue

                if self._closed:
                    return
                changes, last_version, last_status_seq = self._collect_changes(
                    last_version, last_status_seq
                )
                for item in changes:
                    yield item
        finally:
            with self._state_lock:
                self._active_streams -= 1

    def _collect_changes(
        self,
        last_version: int,
        last_status_seq: int,
    ) -> tuple[list[CatalogStreamEvent], int, int]:
        events: list[CatalogStreamEvent] = []
        with self._state_lock:
            current_status_seq = self._status_seq
            current_offline = self._site_offline
            current_version = self._snapshot.version

        if current_status_seq != last_status_seq:
            last_status_seq = current_status_seq
            events.append(CatalogStreamEvent(kind="status", offline=current_offline))
        if current_version != last_version:
            last_version = current_version
            events.append(CatalogStreamEvent(kind="catalog", version=current_version))
        return events, last_version, last_status_seq

    def _arm_waiter(
        self,
        loop: asyncio.AbstractEventLoop,
        last_version: int,
        last_status_seq: int,
    ) -> asyncio.Event | None:
        with self._state_lock:
            if (
                self._closed
                or self._snapshot.version != last_version
                or self._status_seq != last_status_seq
            ):
                return None
            event = self._loop_events.get(loop)
            if event is None or event.is_set():
                event = asyncio.Event()
                self._loop_events[loop] = event
            return event

    def _pop_waiters_locked(self) -> list[tuple[asyncio.AbstractEventLoop, asyncio.Event]]:
        pending = list(self._loop_events.items())
        self._loop_events.clear()
        return pending

    @staticmethod
    def _signal(pending: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]]) -> None:
        for loop, event in pending:
            if not loop.is_closed():
                with suppress(RuntimeError):
                    loop.call_soon_threadsafe(event.set)


catalog_cache = CatalogCache()
