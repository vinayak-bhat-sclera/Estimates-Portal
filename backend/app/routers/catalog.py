"""Catalog — company catalog (Custom Parts / Labor / Fees), AV-iQ seed products,
categories, suppliers, brands and the live AV-iQ proxy.

Mirrors the prototype's Catalog view: a company tree (``co-*``) shown ahead of the
AV-iQ tree, per-product computed pricing, price bands and stock status.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import constants as C
from .. import models, schemas, services
from ..database import get_db
from .auth import require_perm

router = APIRouter(prefix="/catalog", tags=["catalog"])


def _serialize(p: models.Product, cat_settings: dict) -> schemas.ProductOut:
    out = schemas.ProductOut.model_validate(p)
    out.pricing = services.product_pricing(p, cat_settings)
    return out


@router.get("/categories", response_model=list[schemas.CategoryOut])
def list_categories(company: bool | None = Query(None, description="filter to company vs AV-iQ"),
                    db: Session = Depends(get_db)):
    """Category tree roots — company categories first, then AV-iQ. Company category
    counts are computed from products; AV-iQ counts are the marketing tally."""
    stmt = select(models.Category).order_by(models.Category.sort)
    if company is not None:
        stmt = stmt.where(models.Category.is_company == company)
    cats = db.scalars(stmt).all()
    out = []
    for c in cats:
        item = schemas.CategoryOut.model_validate(c)
        if c.is_company:
            item.count = len(db.scalars(
                select(models.Product.id).where(models.Product.cat == c.id)).all())
        out.append(item)
    return out


@router.get("/products", response_model=list[schemas.ProductOut])
def list_products(
    cat: str | None = Query(None, description="category id (e.g. co-labor, audio)"),
    q: str | None = Query(None, description="filter by name / sku / manufacturer"),
    band: str | None = Query(None, description="price band id: u250|b1k|b5k|o5k"),
    stock: str | None = Query(None, description="in|low|out|disc"),
    company: bool | None = Query(None),
    db: Session = Depends(get_db),
):
    stmt = select(models.Product)
    if cat:
        stmt = stmt.where(models.Product.cat == cat)
    if company is not None:
        stmt = stmt.where(models.Product.is_company == company)
    if stock:
        stmt = stmt.where(models.Product.stock == stock)
    products = db.scalars(stmt).all()

    if q:
        ql = q.lower()
        products = [p for p in products
                    if ql in (p.name or "").lower() or ql in (p.sku or "").lower()
                    or ql in (p.mfr or "").lower()]

    band_tests = {
        "u250": lambda pr: pr < 250,
        "b1k": lambda pr: 250 <= pr < 1000,
        "b5k": lambda pr: 1000 <= pr < 5000,
        "o5k": lambda pr: pr >= 5000,
    }
    if band and band in band_tests:
        test = band_tests[band]
        products = [p for p in products if p.price is not None and test(p.price)]

    cs = services.catalog_settings(db)
    return [_serialize(p, cs) for p in products]


@router.put("/company-products/sync")
def sync_company_products(body: list[dict], db: Session = Depends(get_db),
                          user: models.User = Depends(require_perm("editItems", label="editing catalog items"))):
    """Mirror the company catalog (Custom Parts / Labor / Fees). Only touches
    company items — the AV-iQ seed products are left alone."""
    ids = set()
    for row in body:
        pid = row.get("id")
        if not pid:
            continue
        ids.add(pid)
        p = db.get(models.Product, pid)
        if not p:
            p = models.Product(id=pid, is_company=True)
            db.add(p)
        p.cat = row.get("cat", p.cat)
        p.mfr = row.get("mfr", p.mfr or "")
        p.name = row.get("name", p.name or "")
        p.sku = row.get("sku", p.sku or "")
        if "price" in row:
            p.price = row["price"]
            p.msrp = row.get("msrp", row["price"])
        p.icon = row.get("icon", p.icon or "")
        p.blurb = row.get("blurb", p.blurb or "")
        p.is_company = True
    for p in db.scalars(select(models.Product).where(models.Product.is_company.is_(True))).all():
        if p.id not in ids:
            db.delete(p)
    db.commit()
    return {"synced": len(ids)}


@router.get("/products/{product_id}", response_model=schemas.ProductOut)
def get_product(product_id: str, db: Session = Depends(get_db)):
    p = db.get(models.Product, product_id)
    if not p:
        raise HTTPException(404, "Product not found")
    return _serialize(p, services.catalog_settings(db))


def _is_company_cat(db: Session, cat_id: str | None) -> bool:
    """Does this category belong to the company catalog?

    Read from the category ROW, not from the shape of its id. The tree gained tiers,
    and a sub-category is ``cc-4`` — so the old ``id.startswith("co-")`` test filed
    every item added to a sub-category as an AV-iQ product, which made it vanish from
    the company catalog it had just been added to.
    """
    row = db.get(models.Category, cat_id) if cat_id else None
    return bool(row and row.is_company)


@router.post("/products", response_model=schemas.ProductOut, status_code=201)
def create_product(body: schemas.ProductCreate, db: Session = Depends(get_db),
                   user: models.User = Depends(require_perm("editItems", label="editing catalog items"))):
    """Create a company catalog item (Custom Parts / Labor / Fees)."""
    pid = body.id or _next_company_id(db)
    if db.get(models.Product, pid):
        raise HTTPException(409, f"Product {pid} already exists")
    p = models.Product(
        id=pid, cat=body.cat, mfr=body.mfr, name=body.name, sku=body.sku,
        price=body.price, msrp=body.msrp or body.price, cost=body.cost,
        stock=body.stock, qty=body.qty, icon=body.icon, lead=body.lead,
        blurb=body.blurb, is_company=_is_company_cat(db, body.cat))
    db.add(p)
    db.commit()
    db.refresh(p)
    services.forget_buckets()
    return _serialize(p, services.catalog_settings(db))


@router.patch("/products/{product_id}", response_model=schemas.ProductOut)
def update_product(product_id: str, body: schemas.ProductUpdate, db: Session = Depends(get_db),
                   user: models.User = Depends(require_perm("editItems", label="editing catalog items"))):
    p = db.get(models.Product, product_id)
    if not p:
        raise HTTPException(404, "Product not found")
    fields = body.model_dump(exclude_unset=True)
    for field, value in fields.items():
        setattr(p, field, value)
    # Moving an item between categories can move it between catalogs — and can move
    # its pricing bucket with it, since the bucket comes from the category's branch.
    if "cat" in fields:
        p.is_company = _is_company_cat(db, p.cat)
    db.commit()
    db.refresh(p)
    services.forget_buckets()
    return _serialize(p, services.catalog_settings(db))


@router.delete("/products/{product_id}", status_code=204)
def delete_product(product_id: str, db: Session = Depends(get_db),
                   user: models.User = Depends(require_perm("editItems", label="editing catalog items"))):
    p = db.get(models.Product, product_id)
    if not p:
        raise HTTPException(404, "Product not found")
    db.delete(p)
    db.commit()


@router.get("/suppliers", response_model=list[schemas.SupplierOut])
def list_suppliers(db: Session = Depends(get_db)):
    return db.scalars(select(models.Supplier).order_by(models.Supplier.sort)).all()


@router.get("/brands")
def list_brands(db: Session = Depends(get_db)):
    """Distinct manufacturers across the loaded catalog, with product counts."""
    rows = db.scalars(select(models.Product)).all()
    counts: dict[str, int] = {}
    for p in rows:
        if p.mfr:
            counts[p.mfr] = counts.get(p.mfr, 0) + 1
    return [{"name": n, "count": c} for n, c in sorted(counts.items())]


@router.get("/price-bands")
def price_bands():
    return C.PRICE_BANDS


@router.get("/stock-status")
def stock_status():
    return C.STOCK


def _next_company_id(db: Session) -> str:
    existing = set(db.scalars(select(models.Product.id)).all())
    n = 1
    while f"co-p{n}" in existing:
        n += 1
    return f"co-p{n}"
