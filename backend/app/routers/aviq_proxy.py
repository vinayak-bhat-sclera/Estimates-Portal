"""Live AV-iQ catalog proxy.

The prototype calls AV-iQ directly from the browser; these endpoints let the
backend do it instead — solving the mixed-content (plain http) problem and keeping
the Basic-auth credentials server-side. Each endpoint maps to one AV-iQ call.
"""
from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response

from .. import aviq, models
from ..database import get_db
from .auth import current_user

router = APIRouter(prefix="/aviq", tags=["catalog · av-iq"])


@router.get("/status")
def status(user: models.User = Depends(current_user)):
    """Whether the proxy can call out, and if not, exactly which settings are still
    unset. Names only — no value of a credential is ever returned here."""
    from ..config import settings
    return {
        "ready": aviq.aviq_ready(),
        "enabled": settings.aviq_enabled,
        "baseUrl": settings.aviq_base_url,
        "auth": settings.aviq_auth,
        "missing": aviq.missing_config(),
    }


async def _call(api: str, params: dict, mapper=None):
    if not aviq.aviq_ready():
        raise HTTPException(503, "AV-iQ is not configured or is disabled.")
    try:
        rows = await aviq.aviq_get(api, params)
    except RuntimeError as err:
        raise HTTPException(502, str(err))
    return [mapper(r) for r in rows] if mapper else rows


# Big enough for an "enlarge" product shot, small enough that a hostile redirect
# cannot make the server buffer something silly.
_MAX_IMAGE_BYTES = 12 * 1024 * 1024


@router.get("/image")
async def image(src: str = Query(..., description="Absolute AV-iQ image URL")):
    """Serve one AV-iQ product image through this origin.

    Not a convenience — a workaround. ``cdn-images.av-iq.com`` sends its leaf
    certificate twice instead of leaf + intermediate, so a browser that has not
    already cached the DigiCert intermediate rejects every image with
    ``ERR_CERT_AUTHORITY_INVALID``. Here the handshake happens server-side, where
    ``aviq.ssl_context()`` supplies the missing intermediate and verification
    genuinely succeeds.

    ``src`` comes from the caller, so the host is checked against
    ``aviq_image_hosts`` before anything is fetched — this endpoint must never become
    a way to make the server request arbitrary URLs.

    Unlike the data endpoints this needs no credentials, so it stays available even
    when the API side is unconfigured — images already stored on products keep
    working."""
    try:
        upstream = await aviq.fetch_image(src)
    except ValueError as err:
        raise HTTPException(400, str(err))
    except httpx.HTTPError as err:
        raise HTTPException(502, f"Could not fetch that image: {err}")

    if upstream.status_code >= 400:
        raise HTTPException(upstream.status_code if upstream.status_code != 403 else 404,
                            "That image is not available from AV-iQ.")
    body = upstream.content
    if len(body) > _MAX_IMAGE_BYTES:
        raise HTTPException(502, "That image is larger than this proxy will serve.")

    headers = {"Cache-Control": "public, max-age=86400"}
    etag = upstream.headers.get("etag")
    if etag:
        headers["ETag"] = etag
    return Response(content=body, headers=headers,
                    media_type=upstream.headers.get("content-type", "application/octet-stream"))


@router.get("/categories")
async def categories(tier: str = Query("tier1"), id_list: str | None = Query(None, alias="idList"),
               user: models.User = Depends(current_user)):
    params = {"option": tier}
    if id_list:
        params["IDList"] = id_list
    return await _call("getcategoriesjson", params, aviq.map_category)


@router.get("/brands")
async def brands(category_id: str | None = Query(None, alias="categoryId"),
           user: models.User = Depends(current_user)):
    params = {"Category_ID": category_id} if category_id else {}
    return await _call("getmanufacturersjson", params, aviq.map_brand)


@router.get("/products")
async def products(
    option: str = Query("tier1"),
    id: str | None = Query(None),
    keyword: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(24, ge=1, le=100, alias="pageSize"),
             user: models.User = Depends(current_user)):
    params: dict = {"option": option, "pgsize": page_size, "pgnum": page}
    if id:
        params["ID"] = id
    if keyword:
        params["keyword"] = keyword
    return await _call("getproductsjson", params, aviq.map_product)


@router.get("/products/{aviq_id}")
async def product_detail(aviq_id: str,
                   user: models.User = Depends(current_user)):
    """Header + images + specs + features + relations, gathered like the prototype's
    ``loadProductDetail`` (soft-failing on the optional panels)."""
    if not aviq.aviq_ready():
        raise HTTPException(503, "AV-iQ is not configured or is disabled.")
    import asyncio

    async def soft(coro):
        try:
            return await coro
        except RuntimeError:
            return []

    core, images, specs, features, relations = await asyncio.gather(
        soft(aviq.aviq_get("getproductjson", {"ID": aviq_id})),
        soft(aviq.aviq_get("getproductimagesjson", {"ID": aviq_id})),
        soft(aviq.aviq_get("getproductspecsjson", {"ID": aviq_id})),
        soft(aviq.aviq_get("getproductfeaturesjson", {"ID": aviq_id})),
        soft(aviq.aviq_get("getproductrelationjson", {"ID": aviq_id})),
    )
    return {
        "core": core[0] if core else {},
        "images": images,
        "specs": specs,
        "features": features,
        "relations": relations,
    }
