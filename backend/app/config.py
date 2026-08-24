"""Runtime configuration.

Values mirror the constants the prototype hardcodes in its first <script> block
(the AVIQ client) and the house defaults. Override any of them with environment
variables prefixed ``ESTIMATES_`` (e.g. ``ESTIMATES_DATABASE_URL=...``).
"""
from __future__ import annotations

from functools import lru_cache
from typing import Literal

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

    # ── Authentication ──────────────────────────────────────────────────────────
    # THE MASTER SWITCH. Off (the current default), the backend behaves the way the
    # prototype always did: any password opens a known account, endpoints answer
    # without a token, and a group's permissions are shown but never enforced. On,
    # every one of those becomes real — passwords are verified, endpoints demand a
    # bearer token, and a group that cannot edit proposals is refused.
    #
    # The machinery is built and tested either way; this only decides whether it
    # says no. Turn it on with ESTIMATES_AUTH_REQUIRED=true.
    auth_required: bool = False

    # How long a sign-in lasts. Shorter than a working day is hostile; longer than a
    # couple of them means a shared workstation stays signed in overnight.
    session_ttl_hours: int = 12

    # DEVELOPMENT ONLY. Gives every seeded account the password below so the demo
    # data can actually be signed into — it only ever touches users who have NO
    # password set, so it can never overwrite a real one. Turn it off for anything
    # resembling production and set passwords through /auth/password instead.
    seed_passwords: bool = True
    seed_password: str = "estimates"

    # ── Proposal version history ────────────────────────────────────────────────
    # Every autosave that moves a proposal's content is kept as a restorable
    # snapshot. Turn this off and the timeline still reads, it just has nothing to
    # restore from.
    versioning_enabled: bool = True

    # How many snapshots to keep per proposal, oldest dropped first. 0 = unlimited.
    # Snapshots are one-per-stage now, so this is a runaway guard rather than a
    # routine limit — a proposal that has genuinely been through fifty stages is a
    # proposal with a problem.
    version_keep: int = 50

    # ── Portal (the existing platform) ──────────────────────────────────────────
    # Credentials for the HMAC scheme its API uses. All empty by default and read
    # from .env — see app/portal.py for the signing rules. With them unset,
    # portal_ready() is False and the import endpoint answers 503 naming what is
    # missing, rather than failing halfway through a call.
    portal_base_url: str = ""
    portal_app_id: str = ""
    # Obtained from /authenticate/apikeyexchange with a portal username + password.
    portal_user_key: str = ""
    portal_secret: str = ""

    # ── AV-iQ live catalog proxy ────────────────────────────────────────────────
    # The prototype talks to AV-iQ directly from the browser; the backend proxies it
    # so the page is not forced into mixed-content calls and so credentials stay
    # server side.
    #
    # NO CREDENTIAL IS HARDCODED HERE. Every secret below defaults to empty and is
    # read from the environment or from backend/.env, which is gitignored. With them
    # unset `aviq_ready()` is False, `/aviq/*` answers 503 "not configured", and the
    # rest of the app runs on the seeded catalog exactly as before. See .env.example.

    # Everything up to and including the path prefix — the endpoint name from the
    # API documentation (getproductsjson, getcategoriesjson …) is appended to it.
    # Legacy v3.0 was "http://api-v2.av-iq.com:9100/software/v3.0/get".
    aviq_base_url: str = "https://sandbox.api.portal.io"

    # How the request authenticates:
    #   header  application key + secret as request headers (names below)
    #   query   the same pair as query parameters
    #   basic   the legacy v3.0 scheme: HTTP Basic user/pass + a `clientid` param
    #   none    an open endpoint
    aviq_auth: Literal["header", "query", "basic", "none"] = "header"

    # Sandbox / portal credentials. Set in .env, never here.
    aviq_app_key: str = ""
    aviq_secret_key: str = ""
    # What the key and secret are CALLED on the wire. Overridable because the API
    # documentation does not name them, so confirming the scheme is a config change
    # rather than a code change.
    aviq_key_param: str = "X-API-Key"
    aviq_secret_param: str = "X-API-Secret"

    # Every documented endpoint takes UID ("User ID provided by AV-iQ").
    aviq_uid: str = ""

    # Legacy v3.0 Basic-auth scheme only (aviq_auth="basic").
    aviq_client_id: str = ""
    aviq_user: str = ""
    aviq_pass: str = ""

    # ── Images ──────────────────────────────────────────────────────────────────
    aviq_image_base: str = "https://cdn-images.av-iq.com"

    # Serve AV-iQ images through /aviq/image instead of letting the browser fetch
    # cdn-images.av-iq.com directly. That CDN sends its leaf certificate twice rather
    # than leaf + intermediate, so browsers without the DigiCert intermediate already
    # cached refuse every image with ERR_CERT_AUTHORITY_INVALID. Proxying moves the
    # TLS handshake to the server, which supplies the missing intermediate from
    # app/certs/ and so verifies properly. Turn off once AV-iQ fixes their chain.
    aviq_proxy_images: bool = True

    # Hosts /aviq/image will fetch from. This is an SSRF guard: the endpoint takes a
    # URL from the caller, so it must only ever reach AV-iQ.
    aviq_image_hosts: list[str] = ["av-iq.com"]

    # An extra CA bundle to trust for AV-iQ calls, on top of certifi and app/certs/.
    aviq_extra_ca_bundle: str = ""

    aviq_page_size: int = 24
    aviq_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
