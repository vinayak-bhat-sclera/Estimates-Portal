"""Client for the existing Portal API — HMAC signing and the calls we keep.

Only five sections are in scope: Authentication, Proposals, People, Catalog and
Users. AI Proposal Builder and Webhooks are deliberately absent.

The signature
-------------
Transcribed from the collection's pre-request scripts, which are the authoritative
statement of the scheme. A canonical string is built, HMAC-SHA256'd with the API
secret, and sent Base64 in ``X-MSS-SIGNATURE``::

    GET   -> METHOD + BaseUrl + path            + Date + UserApiKey
    POST  -> METHOD + BaseUrl + path + ContentType + Date + UserApiKey

Three details that will cost an afternoon each if missed:

* **The content type is in the string for body-carrying verbs and not for GET.**
  The scripts read it from the request headers, so it is the literal sent value —
  ``application/json``, not a normalised form.
* **``BaseUrl`` is in the string, and it is the configured value verbatim** —
  including scheme, host and any path prefix, with no trailing slash normalisation.
  Sign with a URL that differs from the one dialled and every call 401s.
* **Authentication signs WITHOUT the user key**, because that call is how you obtain
  it. Every other call appends it.

``X-MSS-CUSTOM-DATE`` is an RFC 1123 UTC string (JavaScript's ``toUTCString()``), and
the same value must appear in both the signature and the header — signing one instant
and sending another is the failure that looks like a wrong secret.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import datetime, timezone
from typing import Any

import httpx

from .config import settings

JSON_CT = "application/json"


class PortalError(RuntimeError):
    """A portal call that did not come back usable. Carries the status when there
    was one, so a caller can tell "refused" from "unreachable"."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def portal_ready() -> bool:
    return bool(settings.portal_base_url and settings.portal_app_id
                and settings.portal_secret)


def missing_config() -> list[str]:
    """Setting NAMES that still have to be filled in — never their values."""
    gaps = []
    if not settings.portal_base_url:
        gaps.append("ESTIMATES_PORTAL_BASE_URL")
    if not settings.portal_app_id:
        gaps.append("ESTIMATES_PORTAL_APP_ID")
    if not settings.portal_secret:
        gaps.append("ESTIMATES_PORTAL_SECRET")
    if not settings.portal_user_key:
        gaps.append("ESTIMATES_PORTAL_USER_KEY  (obtain via /authenticate/apikeyexchange)")
    return gaps


def http_date(now: datetime | None = None) -> str:
    """RFC 1123 in GMT — the shape JavaScript's ``toUTCString()`` produces, because
    that is what the reference implementation signs."""
    d = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return d.strftime("%a, %d %b %Y %H:%M:%S GMT")


def sign(method: str, path: str, date: str, *, user_key: str | None = None,
         content_type: str | None = None, base_url: str | None = None,
         secret: str | None = None) -> str:
    """The Base64 HMAC-SHA256 for one request. See the module docstring for the
    canonical string; the ordering here is not arbitrary and must not be tidied."""
    base = (base_url if base_url is not None else settings.portal_base_url) or ""
    message = method.upper() + base + path
    if content_type:
        message += content_type
    message += date
    if user_key:
        message += user_key
    digest = hmac.new((secret if secret is not None else settings.portal_secret).encode("utf-8"),
                      message.encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def headers_for(method: str, path: str, *, content_type: str | None = None,
                authenticated: bool = True) -> dict[str, str]:
    """The four X-MSS headers, plus Content-Type when there is a body.

    ``authenticated=False`` is the key-exchange call: it signs without the user key
    and sends no ``X-MSS-API-USERKEY``, because that header is what it goes to fetch.
    """
    date = http_date()
    user_key = settings.portal_user_key if authenticated else None
    out = {
        "Accept": JSON_CT,
        "X-MSS-API-APPID": settings.portal_app_id,
        "X-MSS-CUSTOM-DATE": date,
        "X-MSS-SIGNATURE": sign(method, path, date, user_key=user_key,
                                content_type=content_type),
    }
    if user_key:
        out["X-MSS-API-USERKEY"] = user_key
    if content_type:
        out["Content-Type"] = content_type
    return out


async def call(method: str, path: str, *, body: Any = None,
               authenticated: bool = True, timeout: float = 30.0) -> Any:
    """One portal call.

    Note the shape the collection uses: several READ endpoints are ``GET`` **with a
    JSON body** (search filters, paging). That is unusual and httpx allows it, but it
    is why ``body`` is not tied to the verb.
    """
    if not portal_ready():
        raise PortalError("Portal is not configured: " + ", ".join(missing_config()))

    content_type = JSON_CT if body is not None else None
    url = settings.portal_base_url.rstrip("/") + path
    hdrs = headers_for(method, path, content_type=content_type, authenticated=authenticated)

    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            res = await client.request(method.upper(), url, headers=hdrs, json=body)
        except httpx.HTTPError as err:
            raise PortalError(f"Could not reach the portal ({path}): {err}") from err

    if res.status_code >= 400:
        detail = ""
        try:
            payload = res.json()
            detail = payload.get("message") or payload.get("error") or ""
        except Exception:
            detail = (res.text or "")[:200]
        raise PortalError(f"Portal {path}: HTTP {res.status_code}"
                          f"{' — ' + detail if detail else ''}", res.status_code)
    if not res.content:
        return None
    try:
        return res.json()
    except ValueError:
        return res.text


# ── The five sections we keep ───────────────────────────────────────────────────
async def exchange_api_key(username: str, password: str) -> Any:
    """``GET /authenticate/apikeyexchange`` — username and password for a User API
    Key. The one call signed without a user key."""
    return await call("GET", "/authenticate/apikeyexchange",
                      body={"userName": username, "password": password},
                      authenticated=False)


async def search_catalog(search_text: str = "", category_id: str = "",
                         brands: list | None = None, suppliers: list | None = None) -> Any:
    """``GET /public/catalog`` — the search the custom-catalog import reads."""
    return await call("GET", "/public/catalog", body={
        "searchText": search_text, "categoryId": category_id,
        "brands": brands or [], "suppliers": suppliers or []})


async def get_catalog_item(item_id: str | int, *, extended: bool = True,
                           item_type: str = "Part") -> Any:
    """``GET /public/catalog/{id}``"""
    return await call("GET", f"/public/catalog/{item_id}",
                      body={"ExtendedDetails": extended, "itemType": item_type})


async def list_people(search_text: str = "", contact_types: list | None = None,
                      page: int = 0, page_size: int = 20,
                      sort_by: str = "ModifiedDate", sort_dir: str = "DESC") -> Any:
    """``GET /public/people``"""
    return await call("GET", "/public/people", body={
        "searchText": search_text, "contactTypes": contact_types or ["Person"],
        "pageNumber": page, "pageSize": page_size,
        "sortBy": sort_by, "sortDirection": sort_dir})


async def get_person(person_id: str | int) -> Any:
    return await call("GET", f"/public/people/{person_id}")


async def get_person_locations(contact_id: str | int) -> Any:
    return await call("GET", f"/public/people/{contact_id}/location")


async def list_users() -> Any:
    """``GET /public/users``"""
    return await call("GET", "/public/users")


async def list_proposals(page: int = 1, page_size: int = 20, **filters: Any) -> Any:
    """``GET /public/proposals``"""
    body = {"statuses": None, "searchText": "", "sortField": "", "sortDirection": "",
            "pageNumber": page, "pageSize": page_size}
    body.update(filters)
    return await call("GET", "/public/proposals", body=body)


async def get_proposal(proposal_id: str | int) -> Any:
    return await call("GET", f"/public/proposals/{proposal_id}")
