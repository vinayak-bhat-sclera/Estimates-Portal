"""Proposal version history — the snapshots behind Restore.

The prototype's timeline already knew which of its events could be restored to
(``MILESTONES``: Saved, Submitted and Changes Required carry ``restore: true``), and
said so honestly when asked: *"Restoring needs a saved snapshot of that version,
which only the server holds."* This module is that server side.

What gets kept
--------------
A snapshot every time a proposal's **content** moves. The frontend autosaves through
``PUT /proposals/sync``; each such save is offered here, and one is stored whenever
the content differs from the newest snapshot already on file. Saves that change
nothing store nothing — sync sends the whole proposal set on every mutation, so
without that test one edit to one proposal would version all nineteen.

What "content" means
--------------------
The record with its ``history`` removed. History is an append-only account of what
happened *to* the proposal, not part of what the proposal *is*; a snapshot that
differed from its predecessor only by a log line would snapshot itself forever.
It is also why a restore keeps the live log rather than rolling it back — see
``restore``.

Snapshots belong to a STAGE
---------------------------
A proposal moves through stages — Draft, Submitted, Changes Required, Accepted — and
those transitions are the only things the history records. Everything done *within* a
stage (adding an item, repricing, editing the description) folds into that stage's
single snapshot rather than adding an entry of its own, so the timeline reads as the
list of places the proposal has been rather than a list of keystrokes.

Concretely: an autosave folds into the newest snapshot when that snapshot is for the
same stage and is still open to folding. A status change captures with ``force``,
which both writes a new row and closes it — so the state a stage *began* in is never
overwritten by the edits that followed, and reverting to "Submitted" lands on what was
actually submitted.

Folding **replaces** what a row held, which is why ``coalescable`` exists: only a row
written by an ordinary autosave, on top of one that already existed, may be discarded
that way. The first snapshot a proposal ever has and every deliberate capture are
closed to it — without that the first edit of a session would fold into the state it
was editing away from, and the one version most worth keeping would be the one
destroyed.
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from . import models
from .config import settings

# The label an ordinary autosave carries. Deliberately the prototype's own "Saved"
# milestone, so a snapshot and a seeded Saved event look the same on the timeline.
AUTOSAVE_LABEL = "Saved"


# ── Time ────────────────────────────────────────────────────────────────────────
def _stamp(dt: datetime) -> str:
    """The "YYYY-MM-DDTHH:MM" shape the history log uses, in local time — the log is
    read by a person sitting in the office the proposal was written in."""
    d = dt.astimezone()
    return f"{d.year:04d}-{d.month:02d}-{d.day:02d}T{d.hour:02d}:{d.minute:02d}"


def _as_utc(dt: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes for values that went in aware. Comparing
    the two raises, so everything is normalised on the way out."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ── Identity of a snapshot ──────────────────────────────────────────────────────
def content_digest(record: dict | None) -> str:
    """A stable hash of a record's content, ``history`` excluded (see module doc)."""
    body = dict(record or {})
    body.pop("history", None)
    blob = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def latest(db: Session, proposal_id: int) -> models.ProposalVersion | None:
    return db.scalars(
        select(models.ProposalVersion)
        .where(models.ProposalVersion.proposal_id == proposal_id)
        .order_by(models.ProposalVersion.created_at.desc(), models.ProposalVersion.id.desc())
        .limit(1)
    ).first()


def history(db: Session, proposal_id: int) -> list[models.ProposalVersion]:
    """Newest first — the order the timeline offers them in."""
    return list(db.scalars(
        select(models.ProposalVersion)
        .where(models.ProposalVersion.proposal_id == proposal_id)
        .order_by(models.ProposalVersion.created_at.desc(), models.ProposalVersion.id.desc())
    ).all())


# ── Writing ─────────────────────────────────────────────────────────────────────
def capture(db: Session, p: models.Proposal, *, label: str = AUTOSAVE_LABEL,
            actor: str | None = None, force: bool = False) -> models.ProposalVersion | None:
    """Offer the proposal's current state as a snapshot.

    Returns the row written (new or coalesced-into), or ``None`` when the content is
    unchanged — which is the common case, because sync sends every proposal on every
    save. ``force`` writes even then, for a snapshot a person asked for explicitly.
    """
    if not settings.versioning_enabled:
        return None

    record = p.record or {}
    digest = content_digest(record)
    prev = latest(db, p.id)

    if prev is not None and prev.digest == digest and not force:
        return None

    now = datetime.now(timezone.utc)
    who = actor or p.owner or ""
    stage = p.status or ""

    # Same stage, still open to folding — then this edit belongs to the snapshot
    # already covering that stage rather than beside it. No time window: a proposal
    # left in Draft for a fortnight is still in Draft, and every edit made in that
    # fortnight is part of the same stage.
    coalesce = (
        prev is not None and not force
        and prev.coalescable and prev.stage == stage
    )
    version = prev if coalesce else models.ProposalVersion(proposal_id=p.id)
    if not coalesce:
        db.add(version)
    # Open to folding only if this snapshot is an edit made on top of one that
    # already existed. A forced capture is a moment someone named, and the very
    # first snapshot is the only earlier state there is — neither may be discarded.
    version.coalescable = not force and prev is not None

    version.stage = stage
    version.at = _stamp(now)
    version.created_at = now
    version.actor = who
    version.label = label
    version.digest = digest
    version.title = p.title or ""
    version.customer = p.customer or ""
    version.owner = p.owner or ""
    version.status = p.status or ""
    version.value = p.value
    # A deep copy, or the snapshot would alias the live record and every later
    # in-place edit to the builder would silently rewrite its own history.
    version.record = copy.deepcopy(record)
    flag_modified(version, "record")

    db.flush()
    prune(db, p.id)
    return version


def prune(db: Session, proposal_id: int) -> int:
    """Drop the oldest snapshots past ``settings.version_keep``. Returns how many."""
    keep = settings.version_keep
    if keep <= 0:
        return 0
    doomed = db.scalars(
        select(models.ProposalVersion.id)
        .where(models.ProposalVersion.proposal_id == proposal_id)
        .order_by(models.ProposalVersion.created_at.desc(), models.ProposalVersion.id.desc())
        .offset(keep)
    ).all()
    if not doomed:
        return 0
    db.execute(delete(models.ProposalVersion).where(models.ProposalVersion.id.in_(doomed)))
    return len(doomed)


def backfill(db: Session) -> int:
    """Give every proposal that has none a first snapshot of where it stands.

    Run at startup. Without it the first edit of a session would be the first
    snapshot a proposal ever had — a restore point holding the state you were
    editing away from, with nothing recording the state you left. The one moment
    that most needs to be recoverable would be the one that never was.

    Empty drafts are skipped. The prototype generates their demo areas on the client
    and mirrors them back, so their first snapshot arrives that way and holds
    something worth going back to, rather than an empty form.
    """
    written = 0
    for p in db.scalars(select(models.Proposal)).all():
        if (p.record or {}).get("areas"):
            if latest(db, p.id) is None and capture(db, p, actor=p.owner) is not None:
                written += 1
    if written:
        db.commit()
    return written


# ── Reading back ────────────────────────────────────────────────────────────────
def restore(db: Session, p: models.Proposal, version: models.ProposalVersion,
            *, actor: str | None = None) -> bool:
    """Put ``p`` back to how it looked at ``version``. Returns whether anything moved.

    Three deliberate choices:

    * **The state being left is snapshotted first**, so a restore is undoable rather
      than a one-way door.
    * **The live history is kept**, not rolled back with the rest. The log is the
      account of what happened, and a restore that erased the record of earlier
      reverts would make the timeline lie. The caller writes the ``Reverted``
      milestone onto that kept log.
    * **Status and its dates are left alone.** The prototype's own reasoning: rolling
      an accepted proposal back to an earlier set of prices "would quietly reopen a
      closed agreement". Restoring content does not reopen a decision about it.
    """
    if content_digest(p.record or {}) == version.digest:
        return False

    capture(db, p, label="Before Revert", actor=actor)

    record = copy.deepcopy(version.record or {})
    record["history"] = list((p.record or {}).get("history") or [])
    p.record = record
    if version.title:
        p.title = version.title
    if version.customer:
        p.customer = version.customer
    flag_modified(p, "record")
    return True
