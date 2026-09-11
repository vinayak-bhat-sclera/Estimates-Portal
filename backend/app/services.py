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
            out = {"id": row.id, "cat": row.cat, "price": row.price, "cost": row.cost,
                   # Which of parts / labor / fees this line prices into. Resolved
                   # HERE, from the custom catalog tree, because a product filed under
                   # "Labor › Programming" carries neither co-labor nor co-fees as its
                   # category and would otherwise be priced as a part — and parts are
                   # discountable where labour is not.
                   "bucket": bucket_for(db, row.cat)}
        cache[pid] = out
        return out

    return resolve


# Category id -> pricing bucket, memoised for the life of the process. The tree
# changes rarely and is read on every single line of every total; re-querying it per
# line turned a 9-line proposal into 9 round trips for an answer that never varies
# within a request.
_BUCKET_CACHE: dict[str, str] = {}


def bucket_for(db: Session, cat_id: str | None) -> str:
    """The pricing bucket a catalog category belongs to.

    Reads ``kind`` off the category, which is stamped with the bucket of its branch
    root. AV-iQ rows carry the default, ``parts``, which is what they have always
    priced as.
    """
    if not cat_id:
        return "parts"
    hit = _BUCKET_CACHE.get(cat_id)
    if hit:
        return hit
    node = db.get(models.Category, cat_id)
    bucket = (node.kind if node and node.kind in ("parts", "labor", "fees") else "parts")
    _BUCKET_CACHE[cat_id] = bucket
    return bucket


def forget_buckets() -> None:
    """Drop the memo. Called whenever the tree is written to — a category moved from
    Labor to Fees must reprice immediately, not after the next restart."""
    _BUCKET_CACHE.clear()


# ── Catalog snapshots on proposal lines ─────────────────────────────────────────
# Fields worth keeping about a product at the moment it was quoted. Not the whole
# record — just enough to render and re-price the line without asking anyone.
SNAPSHOT_FIELDS = ("mfr", "name", "sku", "price", "cost", "icon", "image", "lead", "blurb")


def catalog_snapshot(db: Session, product_id: str | None) -> dict | None:
    """What a line item should remember about its product.

    The AV-iQ catalog is never stored — it is fetched live, because it is theirs and
    it changes. That is the right call for browsing and the wrong one for a quote: a
    proposal accepted last March has to still say what was on it, at the price it was
    on it, whether or not the manufacturer has since renamed the part, repriced it,
    or withdrawn it. So the moment a product goes onto a proposal, the details it was
    quoted with are copied onto the line.

    ``bucket`` travels too. It is what decides parts / labor / fees, and re-deriving
    it later from a category tree that has since been reorganised would silently
    move money between buckets on a closed deal.
    """
    if not product_id:
        return None
    row = db.get(models.Product, product_id)
    if row is None:
        return None
    snap = {f: getattr(row, f, None) for f in SNAPSHOT_FIELDS}
    snap["id"] = row.id
    snap["cat"] = row.cat
    snap["bucket"] = bucket_for(db, row.cat)
    snap["source"] = "company" if row.is_company else "catalog"
    snap["capturedAt"] = _utcnow_stamp()
    return {k: v for k, v in snap.items() if v is not None}


def _utcnow_stamp() -> str:
    from datetime import datetime, timezone
    d = datetime.now(timezone.utc).astimezone()
    return f"{d.year:04d}-{d.month:02d}-{d.day:02d}T{d.hour:02d}:{d.minute:02d}"


def stamp_snapshots(db: Session, record: dict) -> int:
    """Give every line in a proposal record a catalog snapshot, if it has none.

    Idempotent and additive: a line that already carries one is left alone, so the
    details a proposal was quoted with never drift after the fact. Walks options and
    one level of attachments, which is as deep as the builder goes.
    """
    stamped = 0

    def visit(items: list) -> None:
        nonlocal stamped
        for it in items or []:
            if isinstance(it, dict) and not it.get("catalog"):
                snap = catalog_snapshot(db, it.get("p"))
                if snap:
                    it["catalog"] = snap
                    stamped += 1
            if isinstance(it, dict):
                visit(it.get("children") or [])

    for area in record.get("areas") or []:
        for option in area.get("options") or []:
            visit(option.get("items") or [])
    return stamped


def catalog_settings(db: Session) -> dict:
    cfg = db.get(models.Config, "catalog_settings")
    return cfg.value if cfg else {}


def company_tax(db: Session) -> dict:
    cfg = db.get(models.Config, "company_tax")
    return cfg.value if cfg else {}


def proposal_defaults(db: Session) -> dict:
    cfg = db.get(models.Config, "proposal_defaults")
    return cfg.value if cfg else {}


def resolve_pricing(product: models.Product, cat_settings: dict) -> tuple[float, float]:
    """Work out (cost, sell) for one item, honouring its own rules first.

    Three layers, narrowest wins:

    1. ``cost_mode`` / ``sell_mode`` on the item — what "Edit Cost" and "Edit Sell
       Price" set. ``fixed`` is a number in currency; ``percent`` is a rate, so a rule
       like "always 40% over cost" keeps holding after the cost moves.
    2. Settings › Catalog — ``sellBasis`` and ``markup``, the company-wide default.
    3. The house default: cost is ``defaultCostRatio`` of MSRP, sell is MSRP.

    Cost is resolved before sell because a percent sell rule is measured against it.
    """
    # The basis is `msrp`, NOT `price`. `price` holds the resolved sell price once a
    # rule has been applied, so measuring a percent cost against it would feed the
    # answer back into its own input: cost 60% of price, sell 40% over cost, and every
    # save walks the price down (240 -> 210 -> 176 -> 148 ...). `msrp` is pinned when
    # the item is written and never recomputed, which is what makes this stable.
    msrp = product.msrp if product.msrp is not None else (product.price or 0.0)
    ratio = cat_settings.get("defaultCostRatio", pricing.DEFAULT_COST_RATIO)

    # ── cost ──
    if product.cost_mode == "fixed" and product.cost_value is not None:
        cost = float(product.cost_value)
    elif product.cost_mode == "percent" and product.cost_value is not None:
        # A percentage OF MSRP — the shape a distributor discount comes in.
        cost = msrp * float(product.cost_value) / 100.0
    elif isinstance(product.cost, (int, float)):
        cost = float(product.cost)
    else:
        cost = msrp * ratio

    # ── sell ──
    if product.sell_mode == "fixed" and product.sell_value is not None:
        sell = float(product.sell_value)
    elif product.sell_mode == "percent" and product.sell_value is not None:
        # A margin OVER COST, matching how the global 'markup' basis reads, so the
        # two cannot mean different things to two different people.
        sell = cost * (1 + float(product.sell_value) / 100.0)
    elif cat_settings.get("sellBasis") == "markup":
        sell = cost * (1 + cat_settings.get("markup", 0) / 100)
    else:
        sell = msrp

    return pricing.round2(cost), pricing.round2(sell)


def materialise_pricing(product: models.Product, cat_settings: dict) -> None:
    """Write the resolved figures back onto ``cost`` and ``price``.

    The proposal engine reads those two columns, and a line already on a quote reads
    its own snapshot. Materialising here means a per-item rule reaches both without
    the engine learning about modes at all — and it keeps one stored answer rather
    than two places computing their own.
    """
    # Pin the basis before resolving. An item created with a price and no MSRP has one
    # from this moment on, so the next save measures against the same number this one
    # did rather than against whatever the last rule produced.
    if product.msrp is None:
        product.msrp = product.price

    cost, sell = resolve_pricing(product, cat_settings)
    product.cost = cost
    # `price` moves only when a rule actually decided it. Leaving it alone otherwise
    # protects the AV-iQ list price, which is theirs and not ours to overwrite.
    if product.sell_mode:
        product.price = sell


def product_pricing(product: models.Product, cat_settings: dict) -> dict | None:
    """Every money figure for a product in one place — mirrors ``pricing(p)``."""
    msrp = product.msrp if product.msrp is not None else product.price
    if not msrp:
        return None
    cost, sell = resolve_pricing(product, cat_settings)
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
