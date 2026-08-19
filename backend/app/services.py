"""Cross-cutting helpers: product resolution, pricing bridge and serialisers."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models, pricing
from .config import settings


def product_resolver(db: Session):
    """A ``prod(id)`` equivalent backed by the DB, cached per request.

    Resolves the ids proposal line items carry (seed p1..p12, company co-p*, and
    AV-iQ av* ids if they have been imported) to a plain dict the pricing engine
    reads. Falls back to a bare parts line so an unknown id still totals sanely.
    """
    cache: dict[str, dict | None] = {}

    def resolve(pid: str | None) -> dict[str, Any] | None:
        if not pid:
            return None
        if pid in cache:
            return cache[pid]
        row = db.get(models.Product, pid)
        out = None
        if row is not None:
            out = {"id": row.id, "cat": row.cat, "price": row.price, "cost": row.cost}
        cache[pid] = out
        return out

    return resolve


def catalog_settings(db: Session) -> dict:
    cfg = db.get(models.Config, "catalog_settings")
    return cfg.value if cfg else {}


def company_tax(db: Session) -> dict:
    cfg = db.get(models.Config, "company_tax")
    return cfg.value if cfg else {}


def proposal_defaults(db: Session) -> dict:
    cfg = db.get(models.Config, "proposal_defaults")
    return cfg.value if cfg else {}


def product_pricing(product: models.Product, cat_settings: dict) -> dict | None:
    """Every money figure for a product in one place — mirrors ``pricing(p)``.

    cost = msrp * defaultCostRatio; sell = msrp (house default) or a markup from
    cost when the company chose 'markup' in Settings › Catalog.
    """
    msrp = product.price
    if not msrp:
        return None
    ratio = cat_settings.get("defaultCostRatio", pricing.DEFAULT_COST_RATIO)
    cost = product.cost if isinstance(product.cost, (int, float)) else msrp * ratio
    if cat_settings.get("sellBasis") == "markup":
        sell = pricing.round2(cost * (1 + cat_settings.get("markup", 0) / 100))
    else:
        sell = msrp
    profit_pct = ((sell - cost) / sell) * 100 if sell > 0 else 0
    return {
        "msrp": pricing.round2(msrp),
        "cost": pricing.round2(cost),
        "sell": pricing.round2(sell),
        "profitPct": pricing.round2(profit_pct),
    }


def client_name(client: models.Client) -> str:
    if client.kind == "company":
        return client.company or "Unnamed company"
    return f"{client.first} {client.last}".strip() or client.company or "Unnamed client"


def location_one_line(l: models.Location) -> str:
    parts = [l.street, l.suite, l.city, l.state, l.country, l.postal]
    return ", ".join([p for p in parts if p])


def proposal_totals(db: Session, record: dict) -> dict:
    return pricing.pricing_totals(record, product_resolver(db))


def proposal_profit(db: Session, record: dict) -> dict:
    return pricing.profit_totals(record, product_resolver(db))


def aviq_available() -> bool:
    from .aviq import aviq_ready
    return aviq_ready()
