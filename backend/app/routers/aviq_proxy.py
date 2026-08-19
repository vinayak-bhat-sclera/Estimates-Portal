"""Live AV-iQ catalog proxy.

The prototype calls AV-iQ directly from the browser; these endpoints let the
backend do it instead — solving the mixed-content (plain http) problem and keeping
the Basic-auth credentials server-side. Each endpoint maps to one AV-iQ call.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from .. import aviq

router = APIRouter(prefix="/aviq", tags=["catalog · av-iq"])


@router.get("/status")
def status():
    return {"ready": aviq.aviq_ready()}


async def _call(api: str, params: dict, mapper=None):
    if not aviq.aviq_ready():
        raise HTTPException(503, "AV-iQ is not configured or is disabled.")
    try:
        rows = await aviq.aviq_get(api, params)
    except RuntimeError as err:
        raise HTTPException(502, str(err))
    return [mapper(r) for r in rows] if mapper else rows


@router.get("/categories")
async def categories(tier: str = Query("tier1"), id_list: str | None = Query(None, alias="idList")):
    params = {"option": tier}
    if id_list:
        params["IDList"] = id_list
    return await _call("getcategoriesjson", params, aviq.map_category)


@router.get("/brands")
async def brands(category_id: str | None = Query(None, alias="categoryId")):
    params = {"Category_ID": category_id} if category_id else {}
    return await _call("getmanufacturersjson", params, aviq.map_brand)


@router.get("/products")
async def products(
    option: str = Query("tier1"),
    id: str | None = Query(None),
    keyword: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(24, ge=1, le=100, alias="pageSize"),
):
    params: dict = {"option": option, "pgsize": page_size, "pgnum": page}
    if id:
        params["ID"] = id
    if keyword:
        params["keyword"] = keyword
    return await _call("getproductsjson", params, aviq.map_product)


@router.get("/products/{aviq_id}")
async def product_detail(aviq_id: str):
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
