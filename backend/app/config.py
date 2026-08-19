"""Runtime configuration.

Values mirror the constants the prototype hardcodes in its first <script> block
(the AVIQ client) and the house defaults. Override any of them with environment
variables prefixed ``ESTIMATES_`` (e.g. ``ESTIMATES_DATABASE_URL=...``).
"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ESTIMATES_", env_file=".env", extra="ignore")

    app_name: str = "Estimates API"
    version: str = "1.0.0"

    # SQLite lives next to the package by default; swap for Postgres etc. in prod.
    database_url: str = "sqlite:///./estimates.db"

    # Re-seed the database from the prototype constants on startup when empty.
    seed_on_startup: bool = True

    # Browsers open the prototype from file:// or a dev server; allow everything in
    # dev. Lock this down to real origins in production.
    cors_origins: list[str] = ["*"]

    # ── AV-iQ live catalog proxy ────────────────────────────────────────────────
    # The prototype talks to this directly; the backend can proxy it so the browser
    # is not forced to make mixed-content http calls, and so credentials stay server
    # side. Verbatim from the AVIQ constant in Estimates.html.
    aviq_base_url: str = "http://api-v2.av-iq.com:9100/software/v3.0/get"
    aviq_client_id: str = "36b82591898940c58b79008c6cfb9f42"
    aviq_uid: str = "accessonline"
    aviq_user: str = "accessonline"
    aviq_pass: str = "kloJ39Kjs"
    aviq_image_base: str = "https://cdn-images.av-iq.com"
    aviq_page_size: int = 24
    aviq_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
