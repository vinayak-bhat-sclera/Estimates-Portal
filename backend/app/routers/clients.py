"""Clients & locations — the customers a proposal is written for, and their sites.

A client is a person or a company (never both); a person may still carry a company
name. Locations belong to a client and are the addresses a proposal's site is
chosen from.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, schemas, services
from ..database import get_db
from .auth import require_perm

router = APIRouter(prefix="/clients", tags=["clients"])


def _serialize(c: models.Client) -> schemas.ClientOut:
    out = schemas.ClientOut.model_validate(c)
    out.name = services.client_name(c)
    out.locations = [_loc(l) for l in c.locations]
    return out


def _loc(l: models.Location) -> schemas.LocationOut:
    out = schemas.LocationOut.model_validate(l)
    out.oneLine = services.location_one_line(l)
    return out


def _next_id(db: Session, prefix: str, model, attr: str) -> str:
    existing = set(db.scalars(select(getattr(model, attr))).all())
    n = 1
    while f"{prefix}{n}" in existing:
        n += 1
    return f"{prefix}{n}"


@router.get("", response_model=list[schemas.ClientOut])
def list_clients(q: str | None = None, db: Session = Depends(get_db)):
    clients = db.scalars(select(models.Client)).all()
    out = [_serialize(c) for c in clients]
    if q:
        ql = q.lower()
        out = [c for c in out if ql in (c.name or "").lower() or ql in (c.email or "").lower()]
    return out


def _missing_fields(row: dict) -> str | None:
    """The rule, in one place: a first name, an email and a phone.

    A client is always a person now — the named contact a proposal is addressed to —
    with ``company`` an optional line on the same record rather than a second kind.
    The name is what the proposal is addressed to; the email and phone are how it
    gets there, and a client with no way to be reached is one you cannot finish the
    job for.
    """
    missing: list[str] = []
    if not str(row.get("first") or "").strip():
        missing.append("a first name")
    if not str(row.get("email") or "").strip():
        missing.append("an email address")
    if not str(row.get("phone") or "").strip():
        missing.append("a phone number")
    return ("needs " + ", ".join(missing)) if missing else None


@router.put("/sync")
def sync_clients(body: list[dict], db: Session = Depends(get_db),
                 user: models.User = Depends(require_perm("editProposals", label="editing proposals"))):
    """Mirror clients + their locations from the frontend (upsert by id, delete missing).

    The required-field rule is enforced here too, not only on ``POST /clients``: this
    is the path the app actually writes through, so a rule that skipped it would only
    ever apply to callers who were not the product.
    """
    for row in body:
        problem = _missing_fields(row)
        if problem:
            raise HTTPException(
                422, f"Client {row.get('id') or '(new)'}: {problem}")
    ids = set()
    loc_ids = set()
    for row in body:
        cid = row.get("id")
        if not cid:
            continue
        ids.add(cid)
        c = db.get(models.Client, cid)
        if not c:
            c = models.Client(id=cid)
            db.add(c)
        c.kind = row.get("kind", c.kind or "person")
        c.first = row.get("first", c.first or "")
        c.last = row.get("last", c.last or "")
        c.company = row.get("company", c.company or "")
        c.email = row.get("email", c.email or "")
        c.phone = row.get("phone", c.phone or "")
        c.cc_proposals = row.get("ccProposals", row.get("cc_proposals", c.cc_proposals or ""))
        c.cc_invoices = row.get("ccInvoices", row.get("cc_invoices", c.cc_invoices or ""))
        for l in row.get("locations", []):
            lid = l.get("id")
            if not lid:
                continue
            loc_ids.add(lid)
            loc = db.get(models.Location, lid)
            if not loc:
                loc = models.Location(id=lid, client=cid)
                db.add(loc)
            loc.client = cid
            for f in ("street", "suite", "city", "state", "country", "postal"):
                if f in l:
                    setattr(loc, f, l[f])
            loc.def_location = bool(l.get("defLocation", l.get("def_location", loc.def_location)))
            loc.def_billing = bool(l.get("defBilling", l.get("def_billing", loc.def_billing)))
    for c in db.scalars(select(models.Client)).all():
        if c.id not in ids:
            db.delete(c)
    db.commit()
    return {"synced": len(ids)}


@router.get("/{client_id}", response_model=schemas.ClientOut)
def get_client(client_id: str, db: Session = Depends(get_db)):
    c = db.get(models.Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found")
    return _serialize(c)


@router.post("", response_model=schemas.ClientOut, status_code=201)
def create_client(body: schemas.ClientCreate, db: Session = Depends(get_db),
                  user: models.User = Depends(require_perm("editProposals", label="editing proposals"))):
    c = models.Client(id=_next_id(db, "c", models.Client, "id"), **body.model_dump())
    db.add(c)
    db.commit()
    db.refresh(c)
    return _serialize(c)


@router.patch("/{client_id}", response_model=schemas.ClientOut)
def update_client(client_id: str, body: schemas.ClientBase, db: Session = Depends(get_db),
                  user: models.User = Depends(require_perm("editProposals", label="editing proposals"))):
    c = db.get(models.Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(c, field, value)
    db.commit()
    db.refresh(c)
    return _serialize(c)


@router.delete("/{client_id}", status_code=204)
def delete_client(client_id: str, db: Session = Depends(get_db),
                  user: models.User = Depends(require_perm("editProposals", label="editing proposals"))):
    c = db.get(models.Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found")
    db.delete(c)
    db.commit()


@router.get("/{client_id}/locations", response_model=list[schemas.LocationOut])
def list_locations(client_id: str, db: Session = Depends(get_db)):
    if not db.get(models.Client, client_id):
        raise HTTPException(404, "Client not found")
    locs = db.scalars(select(models.Location).where(models.Location.client == client_id)).all()
    return [_loc(l) for l in locs]


@router.post("/{client_id}/locations", response_model=schemas.LocationOut, status_code=201)
def add_location(client_id: str, body: schemas.LocationBase, db: Session = Depends(get_db),
                 user: models.User = Depends(require_perm("editProposals", label="editing proposals"))):
    if not db.get(models.Client, client_id):
        raise HTTPException(404, "Client not found")
    l = models.Location(id=_next_id(db, "l", models.Location, "id"), client=client_id,
                        **body.model_dump())
    db.add(l)
    db.commit()
    db.refresh(l)
    return _loc(l)
