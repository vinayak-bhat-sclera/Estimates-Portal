"""AV-iQ live catalog client — a server-side port of the prototype's AVIQ API
client (the first <script> block of Estimates.html).

Proxying it from the backend fixes the two problems the prototype documents:
the API is plain http on port 9100 (mixed-content blocked from an https page),
and Basic-auth credentials would otherwise sit in client JS. Response shape,
parameter names and quirks are preserved verbatim from the working v3.0 API.
"""
from __future__ import annotations

import base64
import re
from typing import Any

import httpx

from .config import settings


def aviq_ready() -> bool:
    return bool(settings.aviq_enabled and settings.aviq_base_url and settings.aviq_client_id and settings.aviq_uid)


def _enc_path(s: str) -> str:
    """Only the three characters that actually break a URL are escaped (encPath)."""
    return s.replace(" ", "%20").replace("#", "%23").replace("?", "%3F")


def image_url(loc: str | None) -> str:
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


def _url(api: str, params: dict[str, Any] | None) -> tuple[str, dict[str, str]]:
    base = settings.aviq_base_url.rstrip("/")
    query: dict[str, str] = {"clientid": settings.aviq_client_id}
    for k, v in (params or {}).items():
        if v is not None and v != "":
            query[k] = str(v)
    query["uid"] = settings.aviq_uid
    return f"{base}/{api}", query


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
        raise RuntimeError("AV-iQ is not configured.")
    url, query = _url(api, params)
    auth = base64.b64encode(f"{settings.aviq_user}:{settings.aviq_pass}".encode()).decode()
    async with httpx.AsyncClient(timeout=20.0) as client:
        try:
            res = await client.get(url, params=query, headers={
                "Accept": "application/json",
                "Authorization": f"Basic {auth}",
            })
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
