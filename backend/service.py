import hashlib
import hmac
import json
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from threading import Lock
from typing import Annotated, ClassVar

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.orm import Session

from common import Category
from config import ADMIN_EMAIL, ADMIN_PASSWORD
from db import get_db
from models import Product, Supplier
from models.dtos import (
    AdminProductSimpleDto,
    AuthStatusDto,
    EmergencyStatusDto,
    LoginRequestDto,
    ProductWriteDto,
    SupplierSimpleDto,
    SupplierWriteDto,
)
from repository import CatalogRepository

DbSession = Annotated[Session, Depends(get_db)]
AdminSessionCookie = Annotated[str | None, Cookie(alias="admin_session")]
_DB_UNAVAILABLE_ERRORS = (OperationalError, InterfaceError, SQLAlchemyTimeoutError)


class AdminSessionStore:
    """Thread-safe in-memory session token store with TTL, cap, and hashed O(1) lookup."""

    def __init__(self, ttl_seconds: float = 8 * 60 * 60, max_sessions: int = 1000) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_sessions = max_sessions
        self._lock = Lock()
        self._sessions: dict[bytes, float] = {}

    @property
    def ttl_seconds(self) -> int:
        return int(self._ttl_seconds)

    @staticmethod
    def _digest(token: str) -> bytes:
        return hashlib.sha256(token.encode("utf-8")).digest()

    def create(self) -> str:
        token = secrets.token_urlsafe(32)
        digest = self._digest(token)
        now = time.monotonic()
        with self._lock:
            self._prune_locked(now)
            while len(self._sessions) >= self._max_sessions:
                oldest = next(iter(self._sessions))
                del self._sessions[oldest]
            self._sessions[digest] = now + self._ttl_seconds
        return token

    def validate(self, token: str | None) -> bool:
        if not token:
            return False
        digest = self._digest(token)
        now = time.monotonic()
        with self._lock:
            self._prune_locked(now)
            expiry = self._sessions.get(digest)
            return expiry is not None and expiry > now

    def revoke(self, token: str | None) -> None:
        if not token:
            return
        digest = self._digest(token)
        with self._lock:
            self._sessions.pop(digest, None)

    def _prune_locked(self, now: float) -> None:
        for expired_digest in [key for key, exp in self._sessions.items() if exp <= now]:
            del self._sessions[expired_digest]


class StoreService:
    """HTTP service layer for Corner Roast public storefront and admin APIs."""

    SESSION_COOKIE: ClassVar[str] = "admin_session"
    PUBLIC_CACHE_HEADERS: ClassVar[dict[str, str]] = {"Cache-Control": "public, max-age=5"}
    OFFLINE_HEADERS: ClassVar[dict[str, str]] = {"Cache-Control": "no-store"}
    SSE_HEADERS: ClassVar[dict[str, str]] = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }
    SSE_KEEPALIVE_SECONDS: ClassVar[float] = 20.0
    EMERGENCY_PROMPT_MESSAGE: ClassVar[str] = (
        "The system is currently running in emergency mode and there is no database connection. "
        "Your change cannot be saved right now — you may cancel this change and keep serving "
        "the cached storefront, or stop the shop (Site is Offline)."
    )

    def __init__(
        self,
        repository: CatalogRepository | None = None,
        admin_email: str = ADMIN_EMAIL,
        admin_password: str = ADMIN_PASSWORD,
        session_store: AdminSessionStore | None = None,
    ) -> None:
        self._repo = repository or CatalogRepository()
        self._admin_email = admin_email.strip().lower()
        self._admin_password = admin_password
        self._sessions = session_store or AdminSessionStore()
        self.router = APIRouter(prefix="/api")
        self._register_routes()

    @property
    def repository(self) -> CatalogRepository:
        return self._repo

    def _register_routes(self) -> None:
        admin_only = [Depends(self.require_admin)]

        # Public Storefront Endpoints (served from RAM cache via repository)
        self.router.add_api_route("/products", self.list_public_products, methods=["GET"])
        self.router.add_api_route("/products/events", self.stream_product_events, methods=["GET"])
        self.router.add_api_route("/products/{product_id}", self.get_public_product, methods=["GET"])

        # Admin Auth Endpoints
        self.router.add_api_route(
            "/admin/login",
            self.admin_login,
            methods=["POST"],
            response_model=AuthStatusDto,
        )
        self.router.add_api_route(
            "/admin/logout",
            self.admin_logout,
            methods=["POST"],
            response_model=AuthStatusDto,
        )

        # Admin Emergency Mode Endpoints
        self.router.add_api_route(
            "/admin/emergency/status",
            self.get_emergency_status,
            methods=["GET"],
            response_model=EmergencyStatusDto,
            dependencies=admin_only,
        )
        self.router.add_api_route(
            "/admin/emergency/terminate",
            self.terminate_system,
            methods=["POST"],
            response_model=EmergencyStatusDto,
            dependencies=admin_only,
        )
        self.router.add_api_route(
            "/admin/emergency/restore",
            self.restore_system,
            methods=["POST"],
            response_model=EmergencyStatusDto,
            dependencies=admin_only,
        )

        # Admin Supplier Endpoints
        self.router.add_api_route(
            "/admin/suppliers",
            self.list_admin_suppliers,
            methods=["GET"],
            response_model=list[SupplierSimpleDto],
            dependencies=admin_only,
        )
        self.router.add_api_route(
            "/admin/suppliers",
            self.create_admin_supplier,
            methods=["POST"],
            response_model=SupplierSimpleDto,
            status_code=status.HTTP_201_CREATED,
            dependencies=admin_only,
        )

        # Admin Product Endpoints
        self.router.add_api_route(
            "/admin/products",
            self.list_admin_products,
            methods=["GET"],
            response_model=list[AdminProductSimpleDto],
            dependencies=admin_only,
        )
        self.router.add_api_route(
            "/admin/products",
            self.create_admin_product,
            methods=["POST"],
            response_model=AdminProductSimpleDto,
            status_code=status.HTTP_201_CREATED,
            dependencies=admin_only,
        )
        self.router.add_api_route(
            "/admin/products/{product_id}",
            self.update_admin_product,
            methods=["PUT"],
            response_model=AdminProductSimpleDto,
            dependencies=admin_only,
        )
        self.router.add_api_route(
            "/admin/products/{product_id}/publish",
            self.toggle_product_publish,
            methods=["PATCH"],
            response_model=AdminProductSimpleDto,
            dependencies=admin_only,
        )
        self.router.add_api_route(
            "/admin/products/{product_id}",
            self.delete_admin_product,
            methods=["DELETE"],
            status_code=status.HTTP_204_NO_CONTENT,
            dependencies=admin_only,
        )

    def _public_headers(self, version: int) -> dict[str, str]:
        return {**self.PUBLIC_CACHE_HEADERS, "X-Catalog-Version": str(version)}

    @staticmethod
    def _format_catalog_event(version: int) -> str:
        return f"event: catalog\ndata: {json.dumps({'version': version})}\n\n"

    @staticmethod
    def _format_status_event(offline: bool) -> str:
        return f"event: status\ndata: {json.dumps({'offline': offline})}\n\n"

    def _db_unavailable_response(self) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "code": "DB_UNAVAILABLE",
                "emergency_mode": True,
                "detail": self.EMERGENCY_PROMPT_MESSAGE,
            },
            headers=self.OFFLINE_HEADERS,
        )

    def _site_offline_response(self) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "code": "SITE_OFFLINE",
                "detail": "Site is currently offline.",
            },
            headers=self.OFFLINE_HEADERS,
        )

    def require_admin(self, admin_session: AdminSessionCookie = None) -> None:
        if not self._sessions.validate(admin_session):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")

    def _validate_supplier_id(self, db: Session, supplier_id: int | None) -> None:
        if supplier_id is not None and not self._repo.supplier_exists(db, supplier_id):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Supplier not found")

    # --- Public Storefront Handlers ---

    async def list_public_products(
        self,
        category: Category | None = None,
        v: int | None = None,
    ) -> Response:
        _ = v
        if self._repo.site_offline:
            return self._site_offline_response()
        payload, version = self._repo.get_public_products(category)
        return Response(
            content=payload,
            media_type="application/json",
            headers=self._public_headers(version),
        )

    async def stream_product_events(self, request: Request) -> StreamingResponse:
        async def _event_generator() -> AsyncIterator[str]:
            async with aclosing(
                self._repo.subscribe_catalog_updates(self.SSE_KEEPALIVE_SECONDS)
            ) as events:
                async for event in events:
                    if await request.is_disconnected():
                        break
                    if event.kind == "catalog" and event.version is not None:
                        yield self._format_catalog_event(event.version)
                    elif event.kind == "status" and event.offline is not None:
                        yield self._format_status_event(event.offline)
                    else:
                        yield ": keepalive\n\n"

        return StreamingResponse(
            _event_generator(),
            media_type="text/event-stream",
            headers=self.SSE_HEADERS,
        )

    async def get_public_product(self, product_id: int, v: int | None = None) -> Response:
        _ = v
        if self._repo.site_offline:
            return self._site_offline_response()
        payload, version = self._repo.get_public_product(product_id)
        if payload is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
        return Response(
            content=payload,
            media_type="application/json",
            headers=self._public_headers(version),
        )

    # --- Admin Auth Handlers ---

    def admin_login(self, body: LoginRequestDto, response: Response) -> AuthStatusDto:
        email_ok = hmac.compare_digest(body.email, self._admin_email)
        password_ok = hmac.compare_digest(body.password.get_secret_value(), self._admin_password)
        if not (email_ok and password_ok):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials",
            )

        token = self._sessions.create()
        response.set_cookie(
            key=self.SESSION_COOKIE,
            value=token,
            max_age=self._sessions.ttl_seconds,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return AuthStatusDto(authenticated=True)

    def admin_logout(
        self,
        response: Response,
        admin_session: AdminSessionCookie = None,
    ) -> AuthStatusDto:
        self._sessions.revoke(admin_session)
        response.delete_cookie(key=self.SESSION_COOKIE, path="/")
        return AuthStatusDto(authenticated=False)

    # --- Admin Emergency Mode Handlers ---

    def get_emergency_status(self) -> EmergencyStatusDto:
        return self._repo.get_emergency_status()

    def terminate_system(self) -> EmergencyStatusDto:
        return self._repo.terminate_site()

    def restore_system(self, db: DbSession) -> EmergencyStatusDto:
        try:
            return self._repo.restore_site(db)
        except _DB_UNAVAILABLE_ERRORS:
            return self._repo.restore_site(None)

    # --- Admin Supplier Handlers ---

    def list_admin_suppliers(
        self,
        response: Response,
        db: DbSession,
    ) -> list[Supplier] | list[SupplierSimpleDto]:
        try:
            return self._repo.list_suppliers(db)
        except _DB_UNAVAILABLE_ERRORS:
            response.headers["X-Emergency-Cached"] = "1"
            return self._repo.list_cached_suppliers()

    def create_admin_supplier(self, body: SupplierWriteDto, db: DbSession) -> Supplier | Response:
        try:
            return self._repo.get_or_create_supplier(db, body.name)
        except _DB_UNAVAILABLE_ERRORS:
            return self._db_unavailable_response()

    # --- Admin Product Handlers ---

    def list_admin_products(
        self,
        response: Response,
        db: DbSession,
    ) -> list[Product] | list[AdminProductSimpleDto]:
        try:
            return self._repo.list_products(db)
        except _DB_UNAVAILABLE_ERRORS:
            response.headers["X-Emergency-Cached"] = "1"
            return self._repo.list_cached_products()

    def create_admin_product(
        self,
        body: ProductWriteDto,
        db: DbSession,
    ) -> Product | Response:
        try:
            self._validate_supplier_id(db, body.supplier_id)
            return self._repo.create_product(db, body)
        except _DB_UNAVAILABLE_ERRORS:
            return self._db_unavailable_response()

    def update_admin_product(
        self,
        product_id: int,
        body: ProductWriteDto,
        db: DbSession,
    ) -> Product | Response:
        try:
            if not self._repo.product_exists(db, product_id):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Product not found",
                )
            self._validate_supplier_id(db, body.supplier_id)
            updated = self._repo.update_product(db, product_id, body)
            if updated is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Product not found",
                )
            return updated
        except _DB_UNAVAILABLE_ERRORS:
            return self._db_unavailable_response()

    def toggle_product_publish(
        self,
        product_id: int,
        db: DbSession,
    ) -> Product | Response:
        try:
            updated = self._repo.toggle_product_publish(db, product_id)
            if updated is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
            return updated
        except _DB_UNAVAILABLE_ERRORS:
            return self._db_unavailable_response()

    def delete_admin_product(
        self,
        product_id: int,
        db: DbSession,
    ) -> Response:
        try:
            deleted = self._repo.delete_product(db, product_id)
            if not deleted:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        except _DB_UNAVAILABLE_ERRORS:
            return self._db_unavailable_response()


store_service = StoreService()
router = store_service.router
