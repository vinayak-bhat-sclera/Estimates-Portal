"""Bring the Portal's custom items into our own catalog — once, then never again.

The point of this file is the *once*. After it has run, Custom Parts lives in our
database and the Portal is not in the request path for anything. It exists so that
migration is a thing you can repeat while you get it right, not a one-way door you
get one attempt at.

Idempotent by construction
--------------------------
Every row is keyed on ``(source='portal', source_id=<portal id>)``, so running the
import twice updates 346 rows and inserts none. That is what makes it safe to re-run
after fixing a mapping — which you will, because the first mapping is never right.

It also means the import never touches a row somebody has since created here: those
are ``source='local'`` and are matched by nothing.

Two things learned pulling the data
-----------------------------------
**Do not page this endpoint on an unstable sort.** ``sortField=popularity`` has no
tiebreak, so rows shuffle between requests: paging 36 at a time returned 346 rows of
which only 326 were distinct — 8 ids came back two to four times, and by inference
about 20 items were never returned at all. Asking for one page of 500 returned all
346 exactly once. If the set ever outgrows a single page, sort on ``id``.

**Land the raw payload before transforming it.** The bearer token these endpoints
issue lives for five minutes. Writing the response to disk first turns "the token
expired mid-import" from lost data into an inconvenience.
"""
from __future__ import annotations

from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models

SOURCE = "portal"

# Where an imported custom item is filed. The Portal's ``customitem`` type is our
# Custom Parts root; Labor and Fees are separate concepts it does not use.
DEFAULT_CATEGORY = "co-custom"


def _clean(v: Any) -> str:
    return str(v).strip() if v is not None else ""


def map_item(raw: dict) -> dict[str, Any] | None:
    """One Portal custom item -> the columns of our ``products`` row.

    Returns None for a row that should not be imported at all.

    The naming is not a straight copy. The Portal splits an item across ``brand`` /
    ``model`` / ``shortDescription``, and it is the description that reads as the
    item's name — "16/2 65-Strand CL3-Rated Speaker Wire" is what an estimator picks
    off a list, while "Speaker Zone Drop" is who makes it and "Speaker Wire" is the
    model. Mapping ``shortDescription`` to ``name`` is therefore the mapping that
    makes the catalog usable, not the one that matches field names.
    """
    pid = raw.get("id")
    if pid is None:
        return None
    if raw.get("deleted"):
        # Withdrawn upstream. Skipped rather than imported-and-hidden, because a
        # catalog you can search is more useful than one carrying other people's
        # tombstones.
        return None

    price = raw.get("sellPrice")
    cost = raw.get("cost")
    name = _clean(raw.get("shortDescription")) or _clean(raw.get("model")) or f"Item {pid}"

    return {
        # Namespaced, so an imported id can never collide with a hand-made ``co-p*``
        # row or an AV-iQ id.
        "id": f"pc-{pid}",
        "cat": DEFAULT_CATEGORY,
        "mfr": _clean(raw.get("brand")),
        "model_sku": _clean(raw.get("model")),
        "name": name,
        "price": float(price) if isinstance(price, (int, float)) else None,
        "cost": float(cost) if isinstance(cost, (int, float)) else None,
        # Everything the Portal knows that we have no column for. Kept rather than
        # dropped: `isTaxExempt` in particular is a pricing fact, and re-deriving it
        # later would mean going back to a system we are trying to stop depending on.
        "specs": {
            "portalId": pid,
            "imageAssetId": raw.get("imageAssetId"),
            "isTaxExempt": bool(raw.get("isTaxExempt")),
            "isRecurringService": bool(raw.get("isRecurringService")),
            "currency": (raw.get("currency") or {}).get("code"),
            "modifiedDate": raw.get("modifiedDate"),
        },
        "source_id": str(pid),
    }


def import_items(db: Session, rows: Iterable[dict], *,
                 category_id: str = DEFAULT_CATEGORY) -> dict[str, Any]:
    """Upsert a batch of Portal custom items. Returns a report, not just a count —
    a migration that says "346 ok" and nothing else is one you cannot check."""
    target = db.get(models.Category, category_id)
    if target is None or not target.is_company:
        raise ValueError(f"'{category_id}' is not a company catalog category.")

    existing = {
        p.source_id: p for p in db.scalars(
            select(models.Product).where(models.Product.source == SOURCE)).all()
        if p.source_id
    }

    inserted = updated = skipped = 0
    no_price: list[str] = []
    negative_price: list[str] = []

    for raw in rows:
        m = map_item(raw)
        if m is None:
            skipped += 1
            continue

        row = existing.get(m["source_id"]) or db.get(models.Product, m["id"])
        if row is None:
            row = models.Product(id=m["id"])
            db.add(row)
            inserted += 1
        else:
            updated += 1

        row.cat = category_id
        row.mfr = m["mfr"]
        row.sku = m["model_sku"]
        row.name = m["name"]
        row.price = m["price"]
        # msrp mirrors price: the Portal quotes one sell figure, and our pricing
        # derives cost from msrp when no explicit cost is given.
        row.msrp = m["price"]
        row.cost = m["cost"]
        row.blurb = ""
        row.stock = "in"
        row.is_company = True
        row.specs = m["specs"]
        row.source = SOURCE
        row.source_id = m["source_id"]

        if m["price"] is None:
            no_price.append(m["id"])
        elif m["price"] < 0:
            negative_price.append(m["id"])

    db.commit()
    return {
        "inserted": inserted,
        "updated": updated,
        "skipped_deleted": skipped,
        "category": category_id,
        # Surfaced rather than swallowed. Both are legal in the source and both are
        # worth a human deciding about before this catalog is quoted from.
        "items_without_a_price": no_price,
        "items_with_a_negative_price": negative_price,
    }
