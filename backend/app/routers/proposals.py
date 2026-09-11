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
from .. import models, schemas, services, versions
from ..database import get_db
from ..records import blank_proposal, make_area, make_item, new_option
from .auth import current_user, require_perm, restricted_to_own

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


# Once a proposal is won the salesperson is part of the record of who won it —
# commission, follow-up and the account relationship all hang off it. Reassigning it
# after the fact rewrites that. Enforced HERE as well as in the UI, because the
# frontend mirrors the whole proposal set on every save and a stale tab would
# otherwise put the old owner back.
OWNER_LOCKED_STATUSES = {"accepted", "completed"}


def _owner_locked(p: models.Proposal) -> bool:
    return (p.status or "") in OWNER_LOCKED_STATUSES


def _guard_owner(p: models.Proposal, incoming: str | None) -> None:
    """Raise if this change would move a locked proposal's salesperson."""
    if incoming is None or not _owner_locked(p) or incoming == p.owner:
        return
    raise HTTPException(
        409, f"#{p.id} is {p.status}; its salesperson can no longer be changed.")


def _serialize_row(db: Session, p: models.Proposal) -> schemas.ProposalRow:
    row = schemas.ProposalRow.model_validate(p)
    totals = services.proposal_totals(db, p.record or {})
    row.computed = totals["total"] if totals["total"] else None
    return row


def _recompute_value(db: Session, p: models.Proposal, *,
                     label: str | None = versions.AUTOSAVE_LABEL,
                     actor: str | None = None) -> None:
    """Keep the index ``value`` in step with the record — the list totals every row
    with the same engine the builder uses. ``flag_modified`` is required: SQLAlchemy
    does not track in-place mutations of a JSON column, so nested edits to the
    builder record would otherwise never be written back.

    This is also the one place every builder mutation passes through, so it is where
    the state that mutation produced is offered as a restorable snapshot. Pass
    ``label=None`` for a change that should not be a restore point of its own."""
    # Before the totals: a line that has just been added gets the details it was
    # quoted with, and those details include the pricing bucket the totals depend on.
    services.stamp_snapshots(db, p.record or {})
    flag_modified(p, "record")
    totals = services.proposal_totals(db, p.record or {})
    p.value = totals["total"] or None
    p.mod = _now_stamp()
    if label:
        versions.capture(db, p, label=label, actor=actor)


# ── Version snapshots ───────────────────────────────────────────────────────────
def _count_lines(record: dict) -> tuple[int, int]:
    """Areas, and the line items inside each area's SELECTED option — the ones that
    are actually quoted. Attachments count on their own, the way pricing counts them."""
    areas = record.get("areas") or []
    items = 0
    for area in areas:
        options = area.get("options") or []
        idx = area.get("option", 0)
        option = options[idx] if 0 <= idx < len(options) else {}
        for it in option.get("items") or []:
            items += 1 + len(it.get("children") or [])
    return len(areas), items


def _serialize_version(db: Session, v: models.ProposalVersion, *,
                       current_digest: str | None = None,
                       light: bool = False,
                       detail: bool = False) -> schemas.ProposalVersionMeta:
    """``light`` skips the pricing engine. /full carries a snapshot list for every
    proposal on boot, and pricing fifty snapshots apiece to print a number nobody has
    asked to see yet would make signing in slow for no one's benefit."""
    record = v.record or {}
    areas, items = _count_lines(record)
    fields = dict(
        id=v.id, proposal_id=v.proposal_id, at=v.at, created_at=v.created_at,
        actor=v.actor or "", label=v.label or "Saved", stage=v.stage or "",
        title=v.title or "",
        customer=v.customer or "", status=v.status or "", value=v.value,
        areas=areas, items=items,
        current=(current_digest is not None and v.digest == current_digest),
    )
    if not light:
        fields["total"] = services.proposal_totals(db, record)["total"] or None
    if detail:
        return schemas.ProposalVersionDetail(record=record, **fields)
    return schemas.ProposalVersionMeta(**fields)


def _version_list(db: Session, p: models.Proposal, *, light: bool = False
                  ) -> list[schemas.ProposalVersionMeta]:
    """Newest first. Only the newest snapshot matching the live record is flagged
    ``current`` — restoring twice to the same content leaves several with that
    digest, and a timeline with two "you are here" markers on it is a worse answer
    than one."""
    digest = versions.content_digest(p.record or {})
    out = []
    seen_current = False
    for v in versions.history(db, p.id):
        meta = _serialize_version(db, v, current_digest=None if seen_current else digest,
                                  light=light)
        seen_current = seen_current or meta.current
        out.append(meta)
    return out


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
def list_full(db: Session = Depends(get_db), user: models.User = Depends(current_user)):
    """Every proposal WITH its builder record + totals — one call to hydrate the
    frontend's PROPOSALS index and PROPOSAL_RECORDS cache on boot.

    Narrowed by the caller's ``propVis``: a group set to "Only Those Linked to User"
    is never sent anyone else's proposals, rather than being sent them and asked not
    to draw them."""
    mine = restricted_to_own(db, user)
    q = select(models.Proposal).order_by(models.Proposal.id)
    if mine:
        q = q.where(models.Proposal.owner == mine)
    out = []
    for p in db.scalars(q).all():
        detail = schemas.ProposalDetail.model_validate(p)
        detail.totals = services.proposal_totals(db, p.record or {})
        detail.profit = services.proposal_profit(db, p.record or {})
        detail.computed = detail.totals["total"] or None
        detail.versions = _version_list(db, p, light=True)
        out.append(detail)
    return out


def _link_client(db: Session, p: models.Proposal, record: dict) -> None:
    """Point ``client_id`` at whoever the record names — or at nobody."""
    cid = record.get("client") or None
    if cid is not None and db.get(models.Client, cid) is None:
        return                      # not a client we hold; leave the link as it was
    p.client_id = cid


def _link_owner(db: Session, p: models.Proposal) -> None:
    """Match ``owner_id`` to the quoted owner name.

    The name column stays authoritative for display — it is what the proposal was
    quoted under and must not change retroactively. This is only the join key.
    """
    if not p.owner:
        p.owner_id = None
        return
    u = db.scalars(select(models.User).where(models.User.name == p.owner)).first()
    if u is not None:
        p.owner_id = u.id


@router.put("/sync")
def sync_proposals(body: list[dict], db: Session = Depends(get_db),
                   user: models.User = Depends(require_perm("editProposals",
                                                            label="editing proposals"))):
    """Mirror the frontend's full proposal set: upsert every row+record supplied and
    delete any proposal the frontend no longer has.

    This is the autosave path, so it is also where restore points come from: each
    upserted proposal is offered to ``versions.capture``, which stores a snapshot
    only when that proposal's content actually moved. The frontend sends the whole
    set on every keystroke-debounce, so without that test one edit would version all
    nineteen."""
    incoming_ids = set()
    snapshots = 0
    mine = restricted_to_own(db, user)
    existing_ids = {pid for (pid,) in db.execute(select(models.Proposal.id)).all()}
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
        # A caller confined to their own proposals cannot reach anyone else's
        # through the bulk path either.
        if mine and p.id in existing_ids and p.owner != mine:
            continue
        p.title = row.get("title", p.title or "New Proposal")
        p.customer = row.get("customer", p.customer or "")
        _guard_owner(p, row.get("owner"))
        p.owner = row.get("owner", p.owner or C.ME)
        p.status = row.get("status", p.status or "draft")
        p.created = row.get("created", p.created)
        p.submitted = row.get("submitted", p.submitted)
        p.accepted = row.get("accepted", p.accepted)
        p.on = row.get("on", p.on)
        p.mod = row.get("mod") or _now_stamp()
        p.record = record
        # Keep the foreign keys in step with the record.
        #
        # `client_id` and `owner_id` were filled once by the SQLite -> PostgreSQL
        # migration and then never touched again, so they froze at whatever was true
        # that day. Reporting joins on both — /reporting/by-client and
        # /reporting/by-salesperson are GROUP BYs over these columns — which means a
        # proposal whose client was removed still counted towards that client, and
        # one reassigned to another estimator still counted towards the first.
        #
        # Set from the record, which is the thing the app actually edits. Only to a
        # row that exists: a dangling id would violate the FK and take the whole
        # autosave down with it.
        _link_client(db, p, record)
        _link_owner(db, p)
        # The frontend does not know what AV-iQ said about a part; the server does,
        # and this is the moment it is still true. Additive — a line that already
        # carries a snapshot keeps the one it was quoted with.
        services.stamp_snapshots(db, record)
        flag_modified(p, "record")
        # Store the value the frontend reports. The index `value` is an independent
        # field in the prototype (seed data, or whatever the app chooses to show),
        # NOT the builder's computed total — many drafts carry a headline value while
        # their line items are still unpriced. The live computed total is always
        # available separately via GET /proposals/{id} → totals.
        if "value" in row:
            p.value = row.get("value")
        # Flushed first: capture reads p.id, and a brand-new proposal has none until
        # the INSERT goes out.
        db.flush()
        if versions.capture(db, p, label=versions.AUTOSAVE_LABEL, actor=user.name):
            snapshots += 1
    # Reconcile deletes. The ORM cascade takes each proposal's snapshots with it —
    # SQLite does not enforce the foreign key on its own.
    deleted = 0
    for p in db.scalars(select(models.Proposal)).all():
        if p.id in incoming_ids:
            continue
        # Never reconcile away a proposal this caller was not shown in the first
        # place — to a Sales user, everyone else's proposals are simply absent, and
        # absent must not read as deleted.
        if mine and p.owner != mine:
            continue
        db.delete(p)
        deleted += 1
    db.commit()
    return {"synced": len(incoming_ids), "deleted": deleted, "snapshots": snapshots}


@router.get("/{proposal_id}", response_model=schemas.ProposalDetail)
def get_proposal(proposal_id: int, db: Session = Depends(get_db)):
    p = db.get(models.Proposal, proposal_id)
    if not p:
        raise HTTPException(404, "Proposal not found")
    detail = schemas.ProposalDetail.model_validate(p)
    detail.totals = services.proposal_totals(db, p.record or {})
    detail.profit = services.proposal_profit(db, p.record or {})
    detail.computed = detail.totals["total"] or None
    detail.versions = _version_list(db, p)
    return detail


@router.post("", response_model=schemas.ProposalDetail, status_code=201)
def create_proposal(body: schemas.ProposalCreate, db: Session = Depends(get_db),
                    user: models.User = Depends(require_perm("editProposals",
                                                             label="creating proposals"))):
    new_id = (db.scalar(select(models.Proposal.id).order_by(models.Proposal.id.desc())) or 0) + 1
    # Whoever is signed in owns what they create, unless they name someone else.
    owner = body.owner or user.name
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
    db.flush()
    # A restore point from the moment it existed, so the very first edit has an
    # earlier state to go back to.
    versions.capture(db, p, label="Created", actor=owner, force=True)
    db.commit()
    db.refresh(p)
    return get_proposal(new_id, db)


@router.patch("/{proposal_id}", response_model=schemas.ProposalDetail)
def update_proposal(proposal_id: int, body: schemas.ProposalRecordUpdate,
                    db: Session = Depends(get_db),
                    user: models.User = Depends(require_perm("editProposals",
                                                             label="editing proposals"))):
    """Patch the builder record and/or the index identity fields. Recomputes value."""
    p = db.get(models.Proposal, proposal_id)
    if not p:
        raise HTTPException(404, "Proposal not found")
    _guard_owner(p, body.owner)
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
def delete_proposal(proposal_id: int, db: Session = Depends(get_db),
                    user: models.User = Depends(require_perm("editProposals",
                                                             label="deleting proposals"))):
    p = db.get(models.Proposal, proposal_id)
    if not p:
        raise HTTPException(404, "Proposal not found")
    db.delete(p)
    db.commit()


@router.post("/{proposal_id}/clone", response_model=schemas.ProposalDetail, status_code=201)
def clone_proposal(proposal_id: int, db: Session = Depends(get_db),
                   user: models.User = Depends(require_perm("editProposals",
                                                            label="cloning proposals"))):
    src = db.get(models.Proposal, proposal_id)
    if not src:
        raise HTTPException(404, "Proposal not found")
    new_id = (db.scalar(select(models.Proposal.id).order_by(models.Proposal.id.desc())) or 0) + 1
    record = dict(src.record or {})
    record["history"] = [_milestone("Cloned", user.name, _now_stamp(),
                                    detail=f"#{src.id} · {src.title}")]
    clone = models.Proposal(
        id=new_id, title=f"{src.title} (copy)", customer=src.customer, owner=user.name,
        status="draft", created=_now_stamp()[:10], on=_now_stamp()[:10],
        mod=_now_stamp(), record=record)
    db.add(clone)
    db.flush()
    versions.capture(db, clone, label="Cloned", actor=user.name, force=True)
    db.commit()
    return get_proposal(new_id, db)


# ── Status transitions ──────────────────────────────────────────────────────────
@router.post("/{proposal_id}/status", response_model=schemas.ProposalDetail)
def change_status(proposal_id: int, body: schemas.StatusChange, db: Session = Depends(get_db),
                  user: models.User = Depends(require_perm("editProposals",
                                                           label="changing a proposal's status"))):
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
    history.append(_milestone(meta["event"], user.name, stamp, detail=body.detail))
    record["history"] = history
    p.record = record
    flag_modified(p, "record")
    p.mod = stamp
    # A transition is the moment people come back to — "put it back to what we
    # submitted" — so it is always its own restore point, never folded into the
    # autosave that happened to precede it.
    versions.capture(db, p, label=meta["event"], actor=user.name, force=True)
    db.commit()
    return get_proposal(proposal_id, db)


@router.get("/{proposal_id}/history")
def get_history(proposal_id: int, db: Session = Depends(get_db)):
    p = db.get(models.Proposal, proposal_id)
    if not p:
        raise HTTPException(404, "Proposal not found")
    return (p.record or {}).get("history", [])


# ── Versions (restore points) ───────────────────────────────────────────────────
def _load_version(db: Session, proposal_id: int, version_id: int) -> models.ProposalVersion:
    v = db.get(models.ProposalVersion, version_id)
    if not v or v.proposal_id != proposal_id:
        raise HTTPException(404, "Version not found")
    return v


@router.get("/{proposal_id}/versions")
def list_versions(proposal_id: int, db: Session = Depends(get_db),
                  records: bool = Query(False, description="include each snapshot's full record")):
    """Every restore point for one proposal, newest first, each with what it was
    worth and how much of the builder it holds.

    ``records=true`` includes the whole record with each one. That is what the
    frontend's Revert needs — its ``applySnapshot`` swaps a complete record in — and
    it is deliberately opt-in, because the records are large and the list is also
    used just to say what exists."""
    p = _load(db, proposal_id)
    if not records:
        return _version_list(db, p)
    digest = versions.content_digest(p.record or {})
    out, seen_current = [], False
    for v in versions.history(db, p.id):
        meta = _serialize_version(db, v, current_digest=None if seen_current else digest,
                                  detail=True)
        seen_current = seen_current or meta.current
        out.append(meta)
    return out


@router.get("/{proposal_id}/versions/{version_id}", response_model=schemas.ProposalVersionDetail)
def get_version(proposal_id: int, version_id: int, db: Session = Depends(get_db)):
    """One snapshot in full — the record as it stood, for previewing before a
    restore or for diffing two of them."""
    p = _load(db, proposal_id)
    v = _load_version(db, proposal_id, version_id)
    return _serialize_version(db, v, current_digest=versions.content_digest(p.record or {}),
                              detail=True)


@router.post("/{proposal_id}/versions", response_model=schemas.ProposalVersionMeta, status_code=201)
def capture_version(proposal_id: int, label: str = Query("Saved", description="what to call this restore point"),
                    db: Session = Depends(get_db),
                    user: models.User = Depends(require_perm("editProposals",
                                                             label="editing proposals"))):
    """Snapshot the proposal as it stands, on purpose. Unlike autosave this always
    writes — someone naming a restore point means it, whether or not anything has
    changed since the last one."""
    p = _load(db, proposal_id)
    v = versions.capture(db, p, label=label, actor=user.name, force=True)
    db.commit()
    return _serialize_version(db, v, current_digest=versions.content_digest(p.record or {}))


@router.post("/{proposal_id}/versions/{version_id}/restore", response_model=schemas.ProposalDetail)
def restore_version(proposal_id: int, version_id: int, db: Session = Depends(get_db),
                    user: models.User = Depends(require_perm("editProposals",
                                                             label="reverting proposals"))):
    """Put the proposal back to how it looked at this snapshot.

    The state being left is snapshotted first, so this can itself be undone; the live
    history log is kept and a ``Reverted`` milestone written onto it; status and its
    dates are left alone, because rolling prices back is not a decision to reopen a
    closed agreement. Reverting to the state already on screen is a no-op rather than
    an error — it writes nothing and logs nothing."""
    p = _load(db, proposal_id)
    v = _load_version(db, proposal_id, version_id)

    if versions.restore(db, p, v, actor=user.name):
        record = p.record
        history = list(record.get("history") or [])
        # "To <when>", the shape the frontend build uses: the detail names where the
        # proposal went back TO, and when it happened is already the left-hand column.
        history.append(_milestone("Reverted", user.name, _now_stamp(),
                                  detail=f"To {v.at.replace('T', ' ')}"))
        record["history"] = history
        # label=None: the snapshot for this state is written just below, named for
        # what it is, rather than as another anonymous autosave.
        _recompute_value(db, p, label=None)
        versions.capture(db, p, label="Reverted", actor=user.name, force=True)
        db.commit()
    return get_proposal(proposal_id, db)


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
def add_area(proposal_id: int, name: str = Query(""), db: Session = Depends(get_db),
             user: models.User = Depends(require_perm("editProposals", label="editing proposals"))):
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
def delete_area(proposal_id: int, area_id: str, db: Session = Depends(get_db),
                user: models.User = Depends(require_perm("editProposals", label="editing proposals"))):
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
             db: Session = Depends(get_db),
             user: models.User = Depends(require_perm("editProposals", label="editing proposals"))):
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
                sell: float | None = Query(None), db: Session = Depends(get_db),
                user: models.User = Depends(require_perm("editProposals", label="editing proposals"))):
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
def delete_item(proposal_id: int, item_id: str, db: Session = Depends(get_db),
                user: models.User = Depends(require_perm("editProposals", label="editing proposals"))):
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
def update_pricing(proposal_id: int, pricing: dict, db: Session = Depends(get_db),
                   user: models.User = Depends(require_perm("editProposals", label="editing proposals"))):
    """Replace the pricing block (per-bucket discount + tax settings)."""
    p = _load(db, proposal_id)
    record = dict(p.record or {})
    record["pricing"] = pricing
    p.record = record
    _recompute_value(db, p)
    db.commit()
    return get_proposal(proposal_id, db)
