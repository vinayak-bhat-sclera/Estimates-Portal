"""AV-iQ live catalog client.

Proxying AV-iQ from the backend fixes the two problems the prototype documents: the
legacy v3.0 API is plain http on port 9100 (mixed-content blocked from an https
page), and credentials would otherwise sit in client JS. Endpoint names, parameter
names and response quirks follow the AV-iQ API documentation (v5.7).

**Credentials live in the environment, never in this repo** — see ``config.py`` and
``.env.example``. Nothing here has a default that would authenticate anything.

Authentication is a *setting*, not a branch of code you have to edit: the published
documentation lists each endpoint's inputs and outputs but says nothing about the
host, the path prefix or how an application key and secret are transmitted. So the
scheme (``ESTIMATES_AVIQ_AUTH``) and the names the key and secret travel under
(``ESTIMATES_AVIQ_KEY_PARAM`` / ``_SECRET_PARAM``) are configurable, and confirming
what the sandbox actually expects is a one-line change to ``.env``:

    header   key + secret as request headers  (default)
    query    key + secret as query parameters
    basic    legacy v3.0 — HTTP Basic user/pass plus a ``clientid`` query param
    none     an open endpoint
"""
from __future__ import annotations

import base64
import re
import ssl
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import certifi
import httpx

from .config import settings

# Extra CA certificates to trust for AV-iQ, alongside certifi's roots.
_CERT_DIR = Path(__file__).resolve().parent / "certs"


@lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    """A verifying TLS context that can actually complete AV-iQ's chain.

    ``cdn-images.av-iq.com`` presents its **leaf certificate twice** instead of leaf
    + intermediate, so there is no path from it to a trusted root. The certificate
    itself is fine — DigiCert-issued, in date, correct SAN — the server just fails to
    send the intermediate. Clients that already hold that intermediate succeed;
    everything else fails with ``ERR_CERT_AUTHORITY_INVALID``, which is what the
    browser was reporting for every product image.

    Supplying the missing intermediate from ``app/certs/`` lets verification
    **succeed**. Nothing here weakens it: hostname checking and expiry are still
    enforced, and an actually-untrusted certificate is still rejected."""
    ctx = ssl.create_default_context(cafile=certifi.where())
    for pem in sorted(_CERT_DIR.glob("*.pem")) if _CERT_DIR.is_dir() else []:
        try:
            ctx.load_verify_locations(cafile=str(pem))
        except (ssl.SSLError, OSError):
            pass                      # a malformed drop-in must not take the app down
    if settings.aviq_extra_ca_bundle:
        try:
            ctx.load_verify_locations(cafile=settings.aviq_extra_ca_bundle)
        except (ssl.SSLError, OSError):
            pass
    return ctx


def missing_config() -> list[str]:
    """What still has to be set before a call can be made. Names only — never values,
    so this is safe to return from ``/aviq/status``."""
    gaps: list[str] = []
    if not settings.aviq_base_url:
        gaps.append("ESTIMATES_AVIQ_BASE_URL")
    if not settings.aviq_uid:
        gaps.append("ESTIMATES_AVIQ_UID")
    mode = settings.aviq_auth
    if mode in ("header", "query"):
        if not settings.aviq_app_key:
            gaps.append("ESTIMATES_AVIQ_APP_KEY")
        if not settings.aviq_secret_key:
            gaps.append("ESTIMATES_AVIQ_SECRET_KEY")
    elif mode == "basic":
        if not settings.aviq_client_id:
            gaps.append("ESTIMATES_AVIQ_CLIENT_ID")
        if not settings.aviq_user:
            gaps.append("ESTIMATES_AVIQ_USER")
        if not settings.aviq_pass:
            gaps.append("ESTIMATES_AVIQ_PASS")
    return gaps


def aviq_ready() -> bool:
    """False when anything required is unset — which is the shipped state, because no
    credential is committed. The proxy then answers 503 and the app runs on the
    seeded catalog, rather than failing halfway through a request."""
    return bool(settings.aviq_enabled) and not missing_config()


def _enc_path(s: str) -> str:
    """Only the three characters that actually break a URL are escaped (encPath)."""
    return s.replace(" ", "%20").replace("#", "%23").replace("?", "%3F")


def image_source(loc: str | None) -> str:
    """The real upstream URL for an image the API named — absolute where it can be."""
    if not loc:
        return ""
    s = str(loc).strip()
    if not s:
        return ""
    if re.match(r"^(?:https?:)?//(?!/)", s, re.I):
        m = re.match(r"^((?:https?:)?//[^/]+)(/.*)?$", s, re.I)
        return (m.group(1) + _enc_path(m.group(2) or "")) if m else s
    if re.match(r"^data:", s, re.I):
        return s
    base = (settings.aviq_image_base or "").rstrip("/")
    path = _enc_path(s.lstrip("/"))
    return f"{base}/{path}" if base else path


def image_host_allowed(url: str) -> bool:
    """Is this a host /aviq/image may fetch? The endpoint takes a URL from the caller,
    so this is the SSRF guard — matched on the registrable suffix, not a substring, or
    ``av-iq.com.evil.test`` would pass."""
    try:
        parsed = urlparse(url if "//" in url else "//" + url, scheme="https")
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return any(host == h.lower() or host.endswith("." + h.lower())
               for h in settings.aviq_image_hosts if h)


def image_url(loc: str | None) -> str:
    """What the browser should put in an ``<img src>``.

    By default that is our own ``/aviq/image``, not the CDN: see ``ssl_context()`` for
    why fetching AV-iQ images directly fails in the browser. Same-origin also means no
    mixed-content problem, whatever scheme the CDN ends up on."""
    src = image_source(loc)
    if not src or src.lower().startswith("data:"):
        return src
    if not settings.aviq_proxy_images:
        return src
    absolute = ("https:" + src) if src.startswith("//") else src
    if not image_host_allowed(absolute):
        return src                    # not ours to proxy — hand it back untouched
    return "/aviq/image?src=" + quote(absolute, safe="")


async def fetch_image(url: str) -> httpx.Response:
    """One image, fetched with the repaired trust chain. Raises on a bad host."""
    if not image_host_allowed(url):
        raise ValueError("That host is not an AV-iQ image host.")
    async with httpx.AsyncClient(timeout=20.0, verify=ssl_context(),
                                 follow_redirects=True) as client:
        return await client.get(url, headers={"Accept": "image/*,*/*"})


def _request(api: str, params: dict[str, Any] | None) -> tuple[str, dict[str, str], dict[str, str]]:
    """URL, query and headers for one call, assembled according to ``aviq_auth``."""
    base = settings.aviq_base_url.rstrip("/")
    query: dict[str, str] = {}
    headers: dict[str, str] = {"Accept": "application/json"}
    mode = settings.aviq_auth

    if mode == "basic":
        # Legacy v3.0: an opaque clientid on the query string, Basic on top.
        query["clientid"] = settings.aviq_client_id
        auth = base64.b64encode(f"{settings.aviq_user}:{settings.aviq_pass}".encode()).decode()
        headers["Authorization"] = f"Basic {auth}"
    elif mode == "header":
        headers[settings.aviq_key_param] = settings.aviq_app_key
        headers[settings.aviq_secret_param] = settings.aviq_secret_key
    elif mode == "query":
        query[settings.aviq_key_param] = settings.aviq_app_key
        query[settings.aviq_secret_param] = settings.aviq_secret_key

    for k, v in (params or {}).items():
        if v is not None and v != "":
            query[k] = str(v)
    # Every documented endpoint takes UID. Set last so a caller cannot displace it.
    query["uid"] = settings.aviq_uid
    return f"{base}/{api}", query, headers


def _rows(data: Any) -> list[dict]:
    """Success is a bare array; failure is an object — raise on the latter (aviqRows)."""
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return []
    if data.get("error"):
        raise RuntimeError(data["error"].get("message", "AV-iQ returned an error"))
    if data.get("Message"):
        raise RuntimeError(data["Message"])
    for key in ("d", "Table"):
        if isinstance(data.get(key), list):
            return data[key]
    for v in data.values():
        if isinstance(v, list):
            return v
    return []


def field(row: dict, *names: str) -> Any:
    """Read a key by any of its spellings, case-insensitively (field())."""
    for n in names:
        if row.get(n) is not None:
            return row[n]
    lower = {k.lower(): v for k, v in row.items()}
    for n in names:
        v = lower.get(n.lower())
        if v is not None:
            return v
    return None


async def aviq_get(api: str, params: dict[str, Any] | None = None) -> list[dict]:
    if not aviq_ready():
        raise RuntimeError("AV-iQ is not configured: " + (", ".join(missing_config()) or "disabled"))
    url, query, headers = _request(api, params)
    async with httpx.AsyncClient(timeout=20.0, verify=ssl_context()) as client:
        try:
            res = await client.get(url, params=query, headers=headers)
        except httpx.HTTPError as err:
            raise RuntimeError(f"Could not reach AV-iQ ({api}): {err}") from err
    if res.status_code >= 400:
        detail = ""
        try:
            body = res.json()
            detail = (body.get("error") or {}).get("message") or body.get("Message") or ""
        except Exception:
            pass
        raise RuntimeError(f"AV-iQ {api}: HTTP {res.status_code}{(' — ' + detail) if detail else ''}")
    return _rows(res.json())


# ── Mappers (mapProduct / mapCategory / mapBrand) ──────────────────────────────
def map_category(row: dict) -> dict[str, Any]:
    return {
        "id": field(row, "CATEGORY_ID", "ID", "Category_ID"),
        "name": str(field(row, "CATEGORY_DISPLAY_NAME", "DISPLAY_NAME", "Display_Name") or ""),
        "count": int(field(row, "PRODUCTCOUNT", "ProductCount") or 0) if field(row, "PRODUCTCOUNT", "ProductCount") else 0,
    }


def map_brand(row: dict) -> dict[str, Any]:
    return {
        "id": field(row, "MANUFACTURER_ID", "ID"),
        "name": str(field(row, "MANUFACTURER", "Manufacturer") or ""),
        "count": int(field(row, "PRODUCTCOUNT", "ProductCount") or 0) if field(row, "PRODUCTCOUNT", "ProductCount") else 0,
    }


def map_product(row: dict) -> dict[str, Any]:
    msrp = field(row, "MSRP", "Msrp")
    try:
        price = float(msrp) if msrp not in (None, "") else None
    except (TypeError, ValueError):
        price = None
    return {
        "aviqId": field(row, "ID", "PRODUCT_ID"),
        "mfr": str(field(row, "MANUFACTURER", "Manufacturer") or ""),
        "name": str(field(row, "DISPLAY_NAME", "Display_Name", "PRODUCT_NAME") or ""),
        "sku": str(field(row, "SKU_NUMBER", "MODEL_NUMBER", "Model_Number") or ""),
        "price": price,
        "image": image_url(field(row, "IMAGE_SPOTLIGHT", "IMAGE_PATH")),
        "cat": field(row, "T1CAT", "CATEGORY_TIER1_ID"),
    }
