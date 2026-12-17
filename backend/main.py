from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from db import SessionLocal, init_db
from seed import seed_products_if_empty
from service import store_service

DIST_DIR = Path(__file__).resolve().parent / "dist"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    store_service.repository.open()
    init_db()
    with SessionLocal() as db:
        seed_products_if_empty(db)
        store_service.repository.refresh_cache(db)
    try:
        yield
    finally:
        store_service.repository.close()


app = FastAPI(title="Corner Roast API", lifespan=lifespan)
app.include_router(store_service.router)


# --- Static React Frontend (SPA) ---

if (DIST_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST_DIR / "assets"), name="assets")


@app.get("/{full_path:path}")
def serve_spa(full_path: str) -> FileResponse:
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    if full_path:
        candidate = (DIST_DIR / full_path).resolve()
        if candidate.is_relative_to(DIST_DIR.resolve()) and candidate.is_file():
            return FileResponse(candidate)

    index_file = DIST_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Frontend not built")
    return FileResponse(index_file)
