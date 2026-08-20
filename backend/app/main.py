"""FastAPI application entry point.

Wires the routers for every section of the Estimates UI (Catalog, Proposals,
Settings), creates the schema and seeds it from the prototype constants on first
run. Interactive docs at ``/docs``.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import models  # noqa: F401  (register models on Base before create_all)
from . import versions
from .config import settings
from .database import Base, SessionLocal, engine
from .routers import (
    auth,
    aviq_proxy,
    catalog,
    clients,
    meta,
    proposals,
    settings as settings_router,
    users,
)
from .seed import is_empty, seed_all


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if settings.seed_on_startup and is_empty(db):
            seed_all(db)
        # Every proposal that has never been snapshotted gets one of where it stands,
        # so the first edit made against it has somewhere to go back to.
        versions.backfill(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.version,
    summary="Backend for the Aurora “Estimates” prototype — Catalog, Proposals, Settings.",
    description=(
        "A faithful backend for Estimates.html. Every data seam the prototype named "
        "(PRODUCTS, PROPOSALS, USERS, PERM_GROUPS, COMPANY_TAX, CATALOG_SETTINGS, "
        "PROPOSAL_DEFAULTS …) is an endpoint here, and the pricing/tax/profit maths is "
        "a direct port of `pricingTotals` / `profitTotals`."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(meta.router)
app.include_router(auth.router)
app.include_router(catalog.router)
app.include_router(aviq_proxy.router)
app.include_router(clients.router)
app.include_router(proposals.router)
app.include_router(users.router, prefix="/settings")
app.include_router(settings_router.router)


@app.get("/", tags=["meta"])
def root():
    return {
        "name": settings.app_name,
        "version": settings.version,
        "docs": "/docs",
        "sections": {
            "catalog": "/catalog/…  (categories, products, suppliers, brands) + /aviq/… live proxy",
            "proposals": "/proposals/…  (index, builder, areas, items, pricing, status, history)",
            "settings": "/settings/…  (tax, catalog, proposals defaults, users, groups, profile)",
        },
    }


@app.get("/health", tags=["meta"])
def health():
    return {"status": "ok"}


# ── Serve the integrated frontend at /app (same origin → no CORS) ────────────────
_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if _FRONTEND_DIR.is_dir():
    app.mount("/app", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="app")

    @app.get("/ui", include_in_schema=False)
    def _ui_redirect():
        return RedirectResponse(url="/app/")
