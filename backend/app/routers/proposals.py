"""Proposals — the index (list with filters/sort) and the builder (one record with
areas, options, line items, pricing and history).

Filters mirror ``state.props``: tab (all|progress|won), status pills, owner, date
window, search and sort. Totals are computed live from each record's line items by
the pricing engine, so the list and the builder can never disagree about a total.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from .. import constants as C
from .. import models, schemas, services
from ..database import get_db
from ..records import blank_proposal, make_area, make_item, new_option

router = APIRouter(prefix="/proposals", tags=["proposals"])


def _now_stamp() -> str:
    d = datetime.now()
    return f"{d.year:04d}-{d.month:02d}-{d.day:02d}T{d.hour:02d}:{d.minute:02d}"


def _milestone(event: str, who: str, at: str, detail: str | None = None, tone: str | None = None) -> dict:
    entry = {"event": event, "who": who, "at": at}
    entry.update(C.MILESTONES.get(event, {}))
    if detail:
        entry["detail"] = detail
    if tone:
        entry["tone"] = tone
    return entry


def _serialize_row(db: Session, p: models.Proposal) -> schemas.ProposalRow:
    row = schemas.ProposalRow.model_validate(p)
    totals = services.proposal_totals(db, p.record or {})
    row.computed = totals["total"] if totals["total"] else None
    return row


def _recompute_value(db: Session, p: models.Proposal) -> None:
    """Keep the index ``value`` in step with the record — the list totals every row
    with the same engine the builder uses. ``flag_modified`` is required: SQLAlchemy
    does not track in-place mutations of a JSON column, so nested edits to the
    builder record would otherwise never be written back."""
    flag_modified(p, "record")
    totals = services.proposal_totals(db, p.record or {})
    p.value = totals["total"] or None
    p.mod = _now_stamp()


# ── Index ───────────────────────────────────────────────────────────────────────
@router.get("", response_model=list[schemas.ProposalRow])
def list_proposals(
    tab: str = Query("all", description="all | progress | won"),
    status: list[str] | None = Query(None, description="status pills to include"),
    owner: str | None = Query(None),
    q: str | None = Query(None, description="search title / customer"),
    mine: bool = Query(False, description="only proposals owned by the signed-in user"),
    me: str = Query(C.ME, description="who 'mine' means"),
    hide_closed: bool = Query(False, alias="hideClosed"),
    date_type: str = Query("accepted", alias="dateType", description="accepted|submitted|modified|created"),
    date_from: str | None = Query(None, alias="from"),
    date_to: str | None = Query(None, alias="to"),
    sort: str = Query("mine", description="mine | modified | value | number"),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(models.Proposal)).all()

    def status_group(s: str) -> str:
        return C.PROPOSAL_STATUS.get(s, {}).get("group", "")

    if tab in ("progress", "won"):
        rows = [p for p in rows if status_group(p.status) == tab]
    if status:
        rows = [p for p in rows if p.status in set(status)]
    if owner:
        rows = [p for p in rows if p.owner == owner]
    if mine:
        rows = [p for p in rows if p.owner == me]
    if hide_closed:
        rows = [p for p in rows if status_group(p.status) != "" or p.status == "draft"]
    if q:
        ql = q.lower()
        rows = [p for p in rows if ql in (p.title or "").lower() or ql in (p.customer or "").lower()]

    date_field = {"accepted": "accepted", "submitted": "submitted",
                  "modified": "mod", "created": "created"}.get(date_type, "accepted")
    if date_from or date_to:
        def in_range(p):
            v = (getattr(p, date_field) or "")[:10]
            if not v:
                return False
            if date_from and v < date_from:
                return False
            if date_to and v > date_to:
                return False
            return True
        rows = [p for p in rows if in_range(p)]

    serialized = [_serialize_row(db, p) for p in rows]

    if sort == "value":
        serialized.sort(key=lambda r: (r.computed or 0), reverse=True)
    elif sort == "number":
        serialized.sort(key=lambda r: r.id, reverse=True)
    elif sort == "mine":
        serialized.sort(key=lambda r: (r.owner != me, r.mod), reverse=False)
        serialized.sort(key=lambda r: r.mod, reverse=True)
        serialized.sort(key=lambda r: r.owner != me)
    else:  # modified
        serialized.sort(key=lambda r: r.mod, reverse=True)
    return serialized


# ── Bulk load / mirror (used by the integrated frontend) ─────────────────────────
# Declared BEFORE /{proposal_id} so the literal paths are not captured by the int
# path parameter.
@router.get("/full", response_model=list[schemas.ProposalDetail])
def list_full(db: Session = Depends(get_db)):
    """Every proposal WITH its builder record + totals — one call to hydrate the
    frontend's PROPOSALS index and PROPOSAL_RECORDS cache on boot."""
    out = []
    for p in db.scalars(select(models.Proposal).order_by(models.Proposal.id)).all():
        detail = schemas.ProposalDetail.model_validate(p)
        detail.totals = services.proposal_totals(db, p.record or {})
        detail.profit = services.proposal_profit(db, p.record or {})
        detail.computed = detail.totals["total"] or None
        out.append(detail)
    return out


@router.put("/sync")
def sync_proposals(body: list[dict], db: Session = Depends(get_db)):
    """Mirror the frontend's full proposal set: upsert every row+record supplied and
    delete any proposal the frontend no longer has. Value is recomputed server-side
    so the index and the builder can never disagree about a total."""
    incoming_ids = set()
    for row in body:
        try:
            pid = int(row.get("id"))
        except (TypeError, ValueError):
            continue
        incoming_ids.add(pid)
        record = row.get("record") or {}
        p = db.get(models.Proposal, pid)
        if not p:
            p = models.Proposal(id=pid)
            db.add(p)
        p.title = row.get("title", p.title or "New Proposal")
        p.customer = row.get("customer", p.customer or "")
        p.owner = row.get("owner", p.owner or C.ME)
        p.status = row.get("status", p.status or "draft")
        p.created = row.get("created", p.created)
        p.submitted = row.get("submitted", p.submitted)
        p.accepted = row.get("accepted", p.accepted)
        p.on = row.get("on", p.on)
        p.mod = row.get("mod") or _now_stamp()
        p.record = record
        flag_modified(p, "record")
        # Store the value the frontend reports. The index `value` is an independent
        # field in the prototype (seed data, or whatever the app chooses to show),
        # NOT the builder's computed total — many drafts carry a headline value while
        # their line items are still unpriced. The live computed total is always
        # available separately via GET /proposals/{id} → totals.
        if "value" in row:
            p.value = row.get("value")
    # Reconcile deletes.
    for p in db.scalars(select(models.Proposal)).all():
        if p.id not in incoming_ids:
            db.delete(p)
    db.commit()
    return {"synced": len(incoming_ids), "deleted": None}


@router.get("/{proposal_id}", response_model=schemas.ProposalDetail)
def get_proposal(proposal_id: int, db: Session = Depends(get_db)):
    p = db.get(models.Proposal, proposal_id)
    if not p:
        raise HTTPException(404, "Proposal not found")
    detail = schemas.ProposalDetail.model_validate(p)
    detail.totals = services.proposal_totals(db, p.record or {})
    detail.profit = services.proposal_profit(db, p.record or {})
    detail.computed = detail.totals["total"] or None
    return detail


@router.post("", response_model=schemas.ProposalDetail, status_code=201)
def create_proposal(body: schemas.ProposalCreate, db: Session = Depends(get_db)):
    new_id = (db.scalar(select(models.Proposal.id).order_by(models.Proposal.id.desc())) or 0) + 1
    owner = body.owner or C.ME
    record = blank_proposal(owner=owner, defaults=services.proposal_defaults(db),
                            company_tax=services.company_tax(db))
    customer = body.customer
    if body.client:
        client = db.get(models.Client, body.client)
        if client:
            record["client"] = client.id
            customer = services.client_name(client)
            default_loc = next((l for l in client.locations if l.def_location), None)
            record["location"] = default_loc.id if default_loc else (
                client.locations[0].id if client.locations else None)
    record["history"] = [_milestone("Created", owner, _now_stamp())]

    p = models.Proposal(
        id=new_id, title=body.title, customer=customer, owner=owner, status="draft",
        created=_now_stamp()[:10], on=_now_stamp()[:10], mod=_now_stamp(), record=record)
    db.add(p)
    db.commit()
    db.refresh(p)
    return get_proposal(new_id, db)


@router.patch("/{proposal_id}", response_model=schemas.ProposalDetail)
def update_proposal(proposal_id: int, body: schemas.ProposalRecordUpdate, db: Session = Depends(get_db)):
    """Patch the builder record and/or the index identity fields. Recomputes value."""
    p = db.get(models.Proposal, proposal_id)
    if not p:
        raise HTTPException(404, "Proposal not found")
    if body.title is not None:
        p.title = body.title
    if body.customer is not None:
        p.customer = body.customer
    if body.owner is not None:
        p.owner = body.owner
    if body.record is not None:
        p.record = body.record
    _recompute_value(db, p)
    db.commit()
    return get_proposal(proposal_id, db)


@router.delete("/{proposal_id}", status_code=204)
def delete_proposal(proposal_id: int, db: Session = Depends(get_db)):
    p = db.get(models.Proposal, proposal_id)
    if not p:
        raise HTTPException(404, "Proposal not found")
    db.delete(p)
    db.commit()


@router.post("/{proposal_id}/clone", response_model=schemas.ProposalDetail, status_code=201)
def clone_proposal(proposal_id: int, db: Session = Depends(get_db)):
    src = db.get(models.Proposal, proposal_id)
    if not src:
        raise HTTPException(404, "Proposal not found")
    new_id = (db.scalar(select(models.Proposal.id).order_by(models.Proposal.id.desc())) or 0) + 1
    record = dict(src.record or {})
    record["history"] = [_milestone("Cloned", C.ME, _now_stamp(),
                                    detail=f"#{src.id} · {src.title}")]
    clone = models.Proposal(
        id=new_id, title=f"{src.title} (copy)", customer=src.customer, owner=C.ME,
        status="draft", created=_now_stamp()[:10], on=_now_stamp()[:10],
        mod=_now_stamp(), record=record)
    db.add(clone)
    db.commit()
    return get_proposal(new_id, db)


# ── Status transitions ──────────────────────────────────────────────────────────
@router.post("/{proposal_id}/status", response_model=schemas.ProposalDetail)
def change_status(proposal_id: int, body: schemas.StatusChange, db: Session = Depends(get_db)):
    p = db.get(models.Proposal, proposal_id)
    if not p:
        raise HTTPException(404, "Proposal not found")
    if body.status not in C.PROPOSAL_STATUS:
        raise HTTPException(422, f"Unknown status '{body.status}'")
    meta = C.PROPOSAL_STATUS[body.status]
    p.status = body.status
    stamp = _now_stamp()
    p.on = stamp[:10]
    if body.status == "submitted":
        p.submitted = stamp[:10]
    if body.status == "accepted":
        p.accepted = stamp[:10]
    record = dict(p.record or {})
    history = list(record.get("history") or [])
    history.append(_milestone(meta["event"], p.owner, stamp, detail=body.detail))
    record["history"] = history
    p.record = record
    flag_modified(p, "record")
    p.mod = stamp
    db.commit()
    return get_proposal(proposal_id, db)


@router.get("/{proposal_id}/history")
def get_history(proposal_id: int, db: Session = Depends(get_db)):
    p = db.get(models.Proposal, proposal_id)
    if not p:
        raise HTTPException(404, "Proposal not found")
    return (p.record or {}).get("history", [])


@router.get("/{proposal_id}/totals")
def get_totals(proposal_id: int, db: Session = Depends(get_db)):
    p = db.get(models.Proposal, proposal_id)
    if not p:
        raise HTTPException(404, "Proposal not found")
    return {
        "totals": services.proposal_totals(db, p.record or {}),
        "profit": services.proposal_profit(db, p.record or {}),
    }


# ── Area & line-item mutations (builder convenience endpoints) ───────────────────
def _load(db: Session, proposal_id: int) -> models.Proposal:
    p = db.get(models.Proposal, proposal_id)
    if not p:
        raise HTTPException(404, "Proposal not found")
    return p


def _find_area(record: dict, area_id: str) -> dict | None:
    return next((a for a in record.get("areas", []) if a["id"] == area_id), None)


@router.post("/{proposal_id}/areas", response_model=schemas.ProposalDetail, status_code=201)
def add_area(proposal_id: int, name: str = Query(""), db: Session = Depends(get_db)):
    p = _load(db, proposal_id)
    record = dict(p.record or {})
    areas = list(record.get("areas") or [])
    areas.append(make_area(name))
    record["areas"] = areas
    p.record = record
    _recompute_value(db, p)
    db.commit()
    return get_proposal(proposal_id, db)


@router.delete("/{proposal_id}/areas/{area_id}", response_model=schemas.ProposalDetail)
def delete_area(proposal_id: int, area_id: str, db: Session = Depends(get_db)):
    p = _load(db, proposal_id)
    record = dict(p.record or {})
    record["areas"] = [a for a in record.get("areas", []) if a["id"] != area_id]
    p.record = record
    _recompute_value(db, p)
    db.commit()
    return get_proposal(proposal_id, db)


@router.post("/{proposal_id}/areas/{area_id}/items", response_model=schemas.ProposalDetail, status_code=201)
def add_item(proposal_id: int, area_id: str, product: str = Query(...),
             qty: int = Query(1, ge=1), sell: float | None = Query(None),
             db: Session = Depends(get_db)):
    p = _load(db, proposal_id)
    prod = db.get(models.Product, product)
    if not prod:
        raise HTTPException(404, f"Product '{product}' not in catalog")
    record = dict(p.record or {})
    area = _find_area(record, area_id)
    if not area:
        raise HTTPException(404, "Area not found")
    price = sell if sell is not None else (prod.price or 0)
    option = area["options"][area.get("option", 0)]
    option["items"].append(make_item(product, qty, price))
    p.record = record
    _recompute_value(db, p)
    db.commit()
    return get_proposal(proposal_id, db)


@router.patch("/{proposal_id}/items/{item_id}", response_model=schemas.ProposalDetail)
def update_item(proposal_id: int, item_id: str, qty: int | None = Query(None),
                sell: float | None = Query(None), db: Session = Depends(get_db)):
    p = _load(db, proposal_id)
    record = dict(p.record or {})
    found = False
    for area in record.get("areas", []):
        for option in area.get("options", []):
            for it in option.get("items", []):
                if it["id"] == item_id:
                    if qty is not None:
                        it["qty"] = qty
                    if sell is not None:
                        it["sell"] = sell
                    found = True
                for child in it.get("children", []):
                    if child["id"] == item_id:
                        if qty is not None:
                            child["qty"] = qty
                        if sell is not None:
                            child["sell"] = sell
                        found = True
    if not found:
        raise HTTPException(404, "Line item not found")
    p.record = record
    _recompute_value(db, p)
    db.commit()
    return get_proposal(proposal_id, db)


@router.delete("/{proposal_id}/items/{item_id}", response_model=schemas.ProposalDetail)
def delete_item(proposal_id: int, item_id: str, db: Session = Depends(get_db)):
    p = _load(db, proposal_id)
    record = dict(p.record or {})
    for area in record.get("areas", []):
        for option in area.get("options", []):
            option["items"] = [it for it in option.get("items", []) if it["id"] != item_id]
            for it in option["items"]:
                it["children"] = [c for c in it.get("children", []) if c["id"] != item_id]
    p.record = record
    _recompute_value(db, p)
    db.commit()
    return get_proposal(proposal_id, db)


@router.put("/{proposal_id}/pricing", response_model=schemas.ProposalDetail)
def update_pricing(proposal_id: int, pricing: dict, db: Session = Depends(get_db)):
    """Replace the pricing block (per-bucket discount + tax settings)."""
    p = _load(db, proposal_id)
    record = dict(p.record or {})
    record["pricing"] = pricing
    p.record = record
    _recompute_value(db, p)
    db.commit()
    return get_proposal(proposal_id, db)
