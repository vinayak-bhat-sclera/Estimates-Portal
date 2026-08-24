"""Pricing, tax and profit engine — a faithful port of the prototype's
``pricingTotals`` and ``profitTotals`` (Estimates.html).

The rules, verbatim from the source:

* Three buckets — parts / labor / fees. Which bucket a line falls in is decided
  by the catalog category of its product: ``co-labor`` -> labor, ``co-fees`` ->
  fees, everything else -> parts. Never stored on the line.
* A line's own worth is ``qty * sell``. Attachments (``children``) are ONE level
  deep and each contributes ``qty * sell`` independently — the ``combine`` flag
  only moves where a subtotal is displayed, never the amount.
* Only the SELECTED option of an area is quoted (options are alternatives).
* Per-bucket discount ``{mode: 'fixed'|'pct', value}`` — ``pct`` is a percentage
  of the bucket gross, ``fixed`` is a dollar amount; clamped to ``[0, gross]``.
  Labor is NOT discountable (its discount is ignored).
* Tax is applied to each taxed bucket's NET (post-discount) amount:
  ``net[bucket] * rate`` when ``tax.on[bucket]`` is true.
* Total = subtotal + tax.  Profit revenue = net (tax excluded); cost is
  ``unitCost * qty`` summed per bucket.
* Unit cost: a product's explicit ``cost`` if finite, else ``price * COST_RATIO``.
"""
from __future__ import annotations

from typing import Any, Callable

# ── House constants (COMPANY_DATA / COMPANY_TAX in the prototype) ───────────────
DEFAULT_COST_RATIO = 0.715          # COMPANY_DATA.defaultCostRatio
DEFAULT_TAX_RATE = 0.0725           # COMPANY_TAX.rate

# PRICE_CATS — id, label, discountable
PRICE_CATS: list[dict[str, Any]] = [
    {"id": "parts", "label": "Parts", "discountable": True},
    {"id": "labor", "label": "Labor", "discountable": False},
    {"id": "fees", "label": "Fees", "discountable": True},
]
BUCKET_IDS = [c["id"] for c in PRICE_CATS]

# A resolver maps a catalog product id to its product dict ({cat, price, cost?}).
ProductResolver = Callable[[str], dict[str, Any] | None]


def round2(n: float) -> float:
    return round(n * 100) / 100


BUCKETS = ("parts", "labor", "fees")


def line_cat(product: dict[str, Any] | None, line: dict[str, Any] | None = None) -> str:
    """Which bucket a line falls in — parts, labor or fees.

    Three ways to know, in priority order, and the order is the whole point:

    1. **The line's own catalog snapshot.** A quoted line remembers the bucket it was
       quoted in. Re-deriving it from today's catalog would move money between
       buckets on a proposal that has already been sent — reorganise the rate card in
       March and February's accepted quote silently reprices, with labour becoming
       discountable on a deal that was closed on the basis that it was not.
    2. ``bucket`` resolved live from the custom catalog tree, for lines added before
       snapshots existed. A product filed under "Labor › Programming" carries neither
       ``co-labor`` nor ``co-fees`` as its category, so the id alone is not enough.
    3. The literal category id, for the three roots and the oldest records.
    """
    if line:
        snap = line.get("catalog")
        if isinstance(snap, dict) and snap.get("bucket") in BUCKETS:
            return snap["bucket"]
    if product:
        if product.get("bucket") in BUCKETS:
            return product["bucket"]
        if product.get("cat") == "co-labor":
            return "labor"
        if product.get("cat") == "co-fees":
            return "fees"
    return "parts"


def unit_cost(product: dict[str, Any] | None, line: dict[str, Any] | None = None) -> float:
    """Cost per unit — explicit cost if present, else derived from list price.

    The line's own catalog snapshot wins, for the same reason it wins in
    ``line_cat``: it records what the item cost when it was quoted. It is also the
    ONLY source once AV-iQ items stop being stored — the catalog row a proposal was
    built from does not exist locally, so without the snapshot a closed deal's margin
    would silently collapse to 100%.
    """
    for src in (line.get("catalog") if isinstance(line, dict) else None, product):
        if not isinstance(src, dict):
            continue
        cost = src.get("cost")
        if isinstance(cost, (int, float)):
            return float(cost)
        price = src.get("price")
        if isinstance(price, (int, float)) and price:
            return float(price) * DEFAULT_COST_RATIO
    return 0.0


def selected_items(area: dict[str, Any]) -> list[dict[str, Any]]:
    """Items of the SELECTED option only — this is what gets quoted."""
    options = area.get("options") or []
    if not options:
        return []
    idx = area.get("option", 0)
    if not (0 <= idx < len(options)):
        idx = 0
    return options[idx].get("items") or []


def area_lines(area: dict[str, Any]) -> list[dict[str, Any]]:
    """Selected-option items flattened with their one-level attachments."""
    out: list[dict[str, Any]] = []
    for it in selected_items(area):
        out.append(it)
        out.extend(it.get("children") or [])
    return out


def _line_total(it: dict[str, Any]) -> float:
    return float(it.get("qty", 0)) * float(it.get("sell", 0))


def pricing_totals(record: dict[str, Any], resolve: ProductResolver) -> dict[str, Any]:
    """The master totals pass — mirrors ``pricingTotals`` exactly."""
    gross = {b: 0.0 for b in BUCKET_IDS}
    line_given = 0.0

    for area in record.get("areas") or []:
        for it in area_lines(area):
            product = resolve(it.get("p"))
            gross[line_cat(product, it)] += _line_total(it)
            if product and product.get("price") and product["price"] > it.get("sell", 0):
                line_given += (product["price"] - it.get("sell", 0)) * it.get("qty", 0)

    pricing = record.get("pricing") or {}
    discounts = pricing.get("discount") or {}
    tax = pricing.get("tax") or {}
    tax_on = tax.get("on") or {}
    rate = float(tax.get("rate", DEFAULT_TAX_RATE))

    disc = {b: 0.0 for b in BUCKET_IDS}
    net = {b: 0.0 for b in BUCKET_IDS}
    for cat in PRICE_CATS:
        bid = cat["id"]
        if not cat["discountable"]:
            disc[bid] = 0.0
            net[bid] = gross[bid]
            continue
        d = discounts.get(bid) or {"mode": "fixed", "value": 0}
        raw = gross[bid] * (d.get("value", 0) / 100) if d.get("mode") == "pct" else d.get("value", 0)
        disc[bid] = max(0.0, min(float(raw), gross[bid]))
        net[bid] = gross[bid] - disc[bid]

    subtotal = sum(net[b] for b in BUCKET_IDS)
    tax_amount = sum(net[b] * rate for b in BUCKET_IDS if tax_on.get(b))

    return {
        "gross": {k: round2(v) for k, v in gross.items()},
        "discount": {k: round2(v) for k, v in disc.items()},
        "net": {k: round2(v) for k, v in net.items()},
        "subtotal": round2(subtotal),
        "tax": round2(tax_amount),
        "total": round2(subtotal + tax_amount),
        "lineGiven": round2(line_given),
        "taxRate": rate,
        "taxOn": {b: bool(tax_on.get(b)) for b in BUCKET_IDS},
    }


def profit_pct(revenue: float, amount: float) -> float:
    """Margin %, floored at -100% (mirrors ``profitPct``)."""
    if revenue <= 0:
        return 0.0 if amount >= 0 else -100.0
    return max(-100.0, (amount / revenue) * 100)


def profit_totals(record: dict[str, Any], resolve: ProductResolver) -> dict[str, Any]:
    """Cost/margin analysis — mirrors ``profitTotals``. Tax excluded from profit."""
    totals = pricing_totals(record, resolve)
    cost = {b: 0.0 for b in BUCKET_IDS}

    for area in record.get("areas") or []:
        for it in area_lines(area):
            product = resolve(it.get("p"))
            cost[line_cat(product, it)] += unit_cost(product, it) * it.get("qty", 0)

    cats = []
    for cat in PRICE_CATS:
        bid = cat["id"]
        revenue = totals["net"][bid]
        amount = revenue - cost[bid]
        cats.append({
            "id": bid,
            "label": cat["label"],
            "revenue": round2(revenue),
            "cost": round2(cost[bid]),
            "amount": round2(amount),
            "pct": round2(profit_pct(revenue, amount)),
            "used": revenue > 0 or cost[bid] > 0,
        })

    revenue = totals["subtotal"]
    total_cost = sum(cost[b] for b in BUCKET_IDS)
    amount = revenue - total_cost
    return {
        "cats": cats,
        "revenue": round2(revenue),
        "cost": round2(total_cost),
        "amount": round2(amount),
        "pct": round2(profit_pct(revenue, amount)),
    }
