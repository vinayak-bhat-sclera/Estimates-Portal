"""Reporting — the questions a business asks of a pipeline.

This is what the foreign keys were for. Before ``proposals.owner_id`` existed, the
owner was a display name, so "proposals by salesperson" was a string match that broke
the first time somebody's name changed and could not be joined to the users table at
all. The client link was worse: it lived inside the JSON record, where no aggregate
could reach it.

Everything here is a GROUP BY in the database rather than a loop in Python. That is
not premature optimisation — it is the difference between a report that stays correct
as the table grows and one that quietly starts loading every proposal into memory to
count them.

**Totals here are the stored index value, not a recomputed one.** Recomputing means
running the pricing engine over every proposal's record on every request, and the
stored value is what the index and the customer's copy both show. Where the live
computed figure is wanted for a single proposal, ``GET /proposals/{id}/totals``
answers it exactly.
"""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .. import constants as C
from .. import models
from ..database import get_db
from .auth import current_user, restricted_to_own

router = APIRouter(prefix="/reporting", tags=["reporting"])

# Won, for every purpose here. "Completed" is a job that was won and then delivered;
# leaving it out would make every win-rate quietly wrong the moment work finishes.
WON = ("accepted", "completed")
LOST = ("declined", "expired")


def _scope(db: Session, user: models.User):
    """The rows this caller may be shown, honouring ``propVis``."""
    q = select(models.Proposal)
    mine = restricted_to_own(db, user)
    if mine:
        q = q.where(models.Proposal.owner == mine)
    return q, mine


@router.get("/pipeline")
def pipeline(db: Session = Depends(get_db), user: models.User = Depends(current_user)):
    """Count and value by status — the shape of the funnel right now."""
    _, mine = _scope(db, user)
    q = (select(models.Proposal.status,
                func.count(models.Proposal.id),
                func.coalesce(func.sum(models.Proposal.value), 0.0))
         .group_by(models.Proposal.status))
    if mine:
        q = q.where(models.Proposal.owner == mine)

    rows = {s: (n, float(v)) for s, n, v in db.execute(q).all()}
    out = []
    for sid, meta in C.PROPOSAL_STATUS.items():
        n, v = rows.pop(sid, (0, 0.0))
        out.append({"status": sid, "label": meta.get("label", sid.title()),
                    "count": n, "value": round(v, 2)})
    # Anything the vocabulary does not know about still has to be reported, or the
    # totals on this page will not add up to the totals on any other.
    for sid, (n, v) in rows.items():
        out.append({"status": sid, "label": sid.title(), "count": n, "value": round(v, 2)})
    return {"statuses": out,
            "total": {"count": sum(r["count"] for r in out),
                      "value": round(sum(r["value"] for r in out), 2)}}


@router.get("/by-salesperson")
def by_salesperson(db: Session = Depends(get_db), user: models.User = Depends(current_user)):
    """Per-owner pipeline and win rate.

    A LEFT JOIN from users, so somebody with no proposals appears with zeros rather
    than vanishing — "who has nothing in the pipeline" is the question this report is
    most often opened to answer.
    """
    won = func.sum(case((models.Proposal.status.in_(WON), 1), else_=0))
    lost = func.sum(case((models.Proposal.status.in_(LOST), 1), else_=0))
    won_value = func.sum(case((models.Proposal.status.in_(WON), models.Proposal.value), else_=0.0))

    q = (select(models.User.id, models.User.name, models.User.email,
                func.count(models.Proposal.id),
                func.coalesce(func.sum(models.Proposal.value), 0.0),
                func.coalesce(won, 0), func.coalesce(lost, 0),
                func.coalesce(won_value, 0.0))
         .select_from(models.User)
         .outerjoin(models.Proposal, models.Proposal.owner_id == models.User.id)
         .group_by(models.User.id, models.User.name, models.User.email)
         .order_by(func.coalesce(won_value, 0.0).desc()))

    out = []
    for uid, name, email, n, value, w, l, wv in db.execute(q).all():
        decided = (w or 0) + (l or 0)
        out.append({
            "userId": uid, "name": name, "email": email,
            "proposals": n, "value": round(float(value), 2),
            "won": w or 0, "lost": l or 0, "wonValue": round(float(wv), 2),
            # Against DECIDED proposals, not all of them. Counting open drafts as
            # losses makes a busy estimator look worse than an idle one.
            "winRate": round((w or 0) / decided * 100, 1) if decided else None,
        })
    return {"salespeople": out}


@router.get("/by-client")
def by_client(limit: int = Query(20, ge=1, le=200),
              db: Session = Depends(get_db), user: models.User = Depends(current_user)):
    """Which clients the money is with. Joined on ``client_id`` — the link that used
    to exist only inside the JSON record."""
    won_value = func.sum(case((models.Proposal.status.in_(WON), models.Proposal.value), else_=0.0))
    q = (select(models.Client.id, models.Client.company, models.Client.first,
                models.Client.last, models.Client.kind,
                func.count(models.Proposal.id),
                func.coalesce(func.sum(models.Proposal.value), 0.0),
                func.coalesce(won_value, 0.0))
         .select_from(models.Proposal)
         .join(models.Client, models.Proposal.client_id == models.Client.id)
         .group_by(models.Client.id, models.Client.company, models.Client.first,
                   models.Client.last, models.Client.kind)
         .order_by(func.coalesce(func.sum(models.Proposal.value), 0.0).desc())
         .limit(limit))

    out = []
    for cid, company, first, last, kind, n, value, wv in db.execute(q).all():
        name = company if kind == "company" else " ".join(x for x in (first, last) if x)
        out.append({"clientId": cid, "name": name or company or cid, "kind": kind,
                    "proposals": n, "value": round(float(value), 2),
                    "wonValue": round(float(wv), 2)})
    return {"clients": out}


@router.get("/activity")
def activity(days: int = Query(90, ge=1, le=730),
             db: Session = Depends(get_db), user: models.User = Depends(current_user)):
    """Proposals created per month over a window.

    ``created`` is a ``YYYY-MM-DD`` string in this schema, so the month is its first
    seven characters — portable across SQLite and PostgreSQL without a date_trunc
    that only one of them has. It is also why this reads the column rather than
    casting it: a cast would fail on the rows where it is null.
    """
    since = (date.today() - timedelta(days=days)).isoformat()
    month = func.substr(models.Proposal.created, 1, 7)
    q = (select(month, func.count(models.Proposal.id),
                func.coalesce(func.sum(models.Proposal.value), 0.0))
         .where(models.Proposal.created.is_not(None), models.Proposal.created >= since)
         .group_by(month).order_by(month))
    mine = restricted_to_own(db, user)
    if mine:
        q = q.where(models.Proposal.owner == mine)
    return {"since": since,
            "months": [{"month": m, "count": n, "value": round(float(v), 2)}
                       for m, n, v in db.execute(q).all()]}


@router.get("/summary")
def summary(db: Session = Depends(get_db), user: models.User = Depends(current_user)):
    """The handful of numbers a dashboard opens with."""
    mine = restricted_to_own(db, user)
    base = select(models.Proposal)
    if mine:
        base = base.where(models.Proposal.owner == mine)

    def agg(*conditions):
        q = select(func.count(models.Proposal.id),
                   func.coalesce(func.sum(models.Proposal.value), 0.0))
        if mine:
            q = q.where(models.Proposal.owner == mine)
        for cond in conditions:
            q = q.where(cond)
        n, v = db.execute(q).one()
        return {"count": n, "value": round(float(v), 2)}

    open_statuses = [s for s in C.PROPOSAL_STATUS if s not in WON + LOST]
    return {
        "all": agg(),
        "open": agg(models.Proposal.status.in_(open_statuses)),
        "won": agg(models.Proposal.status.in_(WON)),
        "lost": agg(models.Proposal.status.in_(LOST)),
        # Named so a reader knows what it is measured against — a bare "winRate" on a
        # dashboard invites two people to compute it two different ways.
        "winRateOfDecided": _win_rate(agg(models.Proposal.status.in_(WON))["count"],
                                      agg(models.Proposal.status.in_(LOST))["count"]),
        "scope": "own proposals only" if mine else "all proposals",
    }


def _win_rate(won: int, lost: int) -> float | None:
    """None, not zero, when nothing has been decided yet — a 0% win rate and "no
    answer yet" are different facts and a dashboard must not conflate them."""
    decided = won + lost
    return round(won / decided * 100, 1) if decided else None
