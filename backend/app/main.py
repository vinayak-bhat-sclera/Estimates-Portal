"""FastAPI application entry point.

Wires the routers for every section of the Estimates UI (Catalog, Proposals,
Settings), creates the schema and seeds it from the prototype constants on first
run. Interactive docs at ``/docs``.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import models  # noqa: F401  (register models on Base before create_all)
from . import versions
from .config import settings
from .database import IS_SQLITE, Base, SessionLocal, engine
from .routers import (
    auth,
    aviq_proxy,
    catalog,
    clients,
    custom_catalog,
    meta,
    proposals,
    reporting,
    settings as settings_router,
    users,
)
from .seed import is_empty, seed_all, seed_custom_catalog, seed_passwords


def _require_migrations() -> None:
    """Fail loudly if the database has not been migrated to the revision this code
    expects. A mismatch that starts anyway is a process serving requests against a
    schema it does not agree with, and the symptom of that is a column error halfway
    through somebody's save."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import inspect, text

    here = Path(__file__).resolve().parent.parent
    script = ScriptDirectory.from_config(Config(str(here / "alembic.ini")))
    head = script.get_current_head()

    with engine.connect() as conn:
        if not inspect(conn).has_table("alembic_version"):
            raise RuntimeError(
                "The database has no schema yet. Run:  alembic upgrade head")
        current = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()

    if current != head:
        raise RuntimeError(
            f"Database is at revision {current!r} but this code expects {head!r}. "
            f"Run:  alembic upgrade head")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Schema is Alembic's job, not the app's.
    #
    # `create_all` only ever creates MISSING TABLES — it silently ignores a table
    # whose columns have changed, which is exactly how this project ended up
    # reschema-ing by deleting the database file. Leaving it in would also mean a
    # process starting against an un-migrated database would half-create the schema
    # and mask the fact that `alembic upgrade head` had not been run.
    #
    # It stays for SQLite, where it is the convenience that makes a throwaway dev
    # database work with no ceremony.
    if IS_SQLITE:
        Base.metadata.create_all(bind=engine)
    else:
        _require_migrations()
    db = SessionLocal()
    try:
        if settings.seed_on_startup and is_empty(db):
            seed_all(db)
        # The company catalog tree — additive, so it is safe on every boot.
        seed_custom_catalog(db)
        # Only ever fills in accounts that have NO password — see seed_passwords().
        granted = seed_passwords(db)
        if granted:
            print(f"[auth] {granted} seeded account(s) given the development password "
                  f"'{settings.seed_password}'. Set ESTIMATES_SEED_PASSWORDS=false to stop this.")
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

# Reading is as gated as writing: a proposal list is commercially sensitive, and an
# endpoint that answers without a token is one an unauthenticated caller can scrape.
# /auth is the exception — it is how you get a token — and so is the AV-iQ image
# proxy, because a browser sends no Authorization header for an <img src>. That
# endpoint carries no data of ours: it fetches from a fixed allow-list of AV-iQ
# hosts and returns bytes the vendor already serves publicly.
_signed_in = [Depends(auth.current_user)]

app.include_router(auth.router)
app.include_router(meta.router, dependencies=_signed_in)
app.include_router(catalog.router, dependencies=_signed_in)
app.include_router(custom_catalog.router, dependencies=_signed_in)
app.include_router(aviq_proxy.router)
app.include_router(clients.router, dependencies=_signed_in)
app.include_router(proposals.router, dependencies=_signed_in)
app.include_router(reporting.router, dependencies=_signed_in)
app.include_router(users.router, prefix="/settings", dependencies=_signed_in)
app.include_router(settings_router.router, dependencies=_signed_in)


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

    class _NoStoreStatic(StaticFiles):
        """Serve the app without letting the browser cache it.

        `integration.js` has no version in its URL, so a browser that has cached it
        keeps running the old copy through reloads — including hard ones. This has
        cost hours more than once: the file on disk is correct, the server sends the
        correct bytes, and the page runs code from last week. The symptom is a
        feature that "did not take effect" with nothing wrong anywhere you look.

        Development ergonomics beat a caching win nobody measured here: the whole app
        is served from localhost. Put a CDN or a fingerprinted filename in front of it
        before this matters in production.
        """

        def is_not_modified(self, response_headers, request_headers) -> bool:
            return False        # never answer 304 for the app shell

        async def get_response(self, path, scope):
            response = await super().get_response(path, scope)
            response.headers["Cache-Control"] = "no-store, must-revalidate"
            # MutableHeaders has no .pop(); `del` is the supported removal, and it
            # raises when the key is absent.
            for header in ("etag", "last-modified"):
                if header in response.headers:
                    del response.headers[header]
            return response

    @app.get("/app/index.html", include_in_schema=False)
    @app.get("/app/", include_in_schema=False)
    def _app_shell():
        """Serve the app shell with its script and stylesheet URLs versioned.

        `no-store` on the response was not enough. A browser keeps its parsed-script
        cache separately from its HTTP cache, so `<script src="integration.js">` kept
        executing a copy from earlier in the day while a `fetch()` of the same URL
        returned the current file — the page ran last week's code and every check
        said the server was fine. A fresh tab did it too.

        The only reliable fix is to make it a different URL. The version is the
        modification time of the file itself, so it changes exactly when the file
        does and there is no build step to forget.
        """
        html = (_FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
        for asset in ("integration.js", "styles.css", "tokens.css"):
            f = _FRONTEND_DIR / asset
            if f.is_file():
                html = html.replace(f'"{asset}"', f'"{asset}?v={int(f.stat().st_mtime)}"')
        return HTMLResponse(html, headers={"Cache-Control": "no-store, must-revalidate"})

    app.mount("/app", _NoStoreStatic(directory=str(_FRONTEND_DIR), html=True), name="app")

    @app.get("/ui", include_in_schema=False)
    def _ui_redirect():
        return RedirectResponse(url="/app/")


# ── Uploaded item images ─────────────────────────────────────────────────────────
# Served with ordinary caching, unlike the app shell above: the filename is a uuid, so
# a changed picture is a different URL and there is nothing stale to serve.
#
# Mounted unconditionally and created if missing, because a mount that only appears
# once somebody uploads means the first image 404s until the next restart.
_UPLOAD_DIR = Path(__file__).resolve().parent.parent / "uploads"
_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(_UPLOAD_DIR)), name="uploads")
