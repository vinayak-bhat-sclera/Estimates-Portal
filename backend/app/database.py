"""SQLAlchemy engine, session factory, declarative base, and the portable column types.

Runs on **PostgreSQL** in anything real and on **SQLite** for a throwaway dev database,
from the same models. `ESTIMATES_DATABASE_URL` decides which:

    postgresql+psycopg://estimates:estimates@localhost:5432/estimates
    sqlite:///./estimates.db

The engine differs in three ways that matter, and all three are handled here rather
than at the call sites:

* **Connection pooling.** Postgres connections are expensive and finite; SQLite's are
  a file handle. Pooling settings are applied only where they mean something.
* **`check_same_thread`.** A SQLite-only escape hatch, meaningless and rejected
  elsewhere.
* **JSON vs JSONB.** See ``JSONType`` below — this is the one that changes what the
  database can *do*, not just how it connects.
"""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.types import JSON, TypeDecorator

from .config import settings

IS_SQLITE = settings.database_url.startswith("sqlite")


class JSONType(TypeDecorator):
    """``JSONB`` on PostgreSQL, ``JSON`` on SQLite — chosen per dialect at DDL time.

    Not cosmetic. Postgres stores JSON as text and re-parses it on every access;
    JSONB stores a decomposed binary form, which is what makes it **indexable**. The
    proposal builder record and the per-line catalog snapshots live in these columns,
    and the questions worth asking of them — which proposals quote a given part, what
    did we quote it at, which ones carry a discount — are only answerable at speed
    against JSONB with a GIN index.

    SQLite has neither, and does not need them at the size a dev database runs at.
    """
    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(JSONB())
        return dialect.type_descriptor(JSON())


def _engine_kwargs() -> dict:
    if IS_SQLITE:
        # One writer, and the connection is shared across FastAPI's threadpool.
        return {"connect_args": {"check_same_thread": False}}
    return {
        # Sized for a small team's app server, not for a benchmark: enough that a
        # burst of autosaves does not queue, few enough that the database is not
        # holding hundreds of idle backends.
        "pool_size": 10,
        "max_overflow": 20,
        # Recycle before common idle timeouts (PgBouncer, cloud proxies) close a
        # connection underneath us, and check liveness on checkout so a dropped
        # connection surfaces as a retry rather than as a failed request.
        "pool_recycle": 1800,
        "pool_pre_ping": True,
        "connect_args": {"application_name": "estimates-api"},
    }


engine = create_engine(settings.database_url, future=True, **_engine_kwargs())
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a request-scoped session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
