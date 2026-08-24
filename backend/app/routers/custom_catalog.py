"""The company's own catalog — Custom Parts, Labor, Fees, and any tier beneath them.

Rows live in the shared ``categories`` table with ``is_company = True``; the rows with
False are AV-iQ's top tier, kept only as an offline fallback and not editable here.
One table, because these ARE catalog categories and ``products.cat`` has always
pointed at it — a second table meant the same three roots existed twice.

This is the one catalog this system stores. Everything AV-iQ knows is fetched live
through ``/aviq/*`` and never persisted, because it is theirs and it changes without
telling us; what a dealer builds — their rate card, their fabrication parts, their
fee schedule — is ours, and it lives here.

The tree
--------
Three roots ship with the product and cannot be deleted: ``co-custom`` (parts),
``co-labor`` (labor) and ``co-fees`` (fees). Beneath them the depth is unbounded, so
"Labor" can hold "Programming" and "Rack Build" and those can hold more.

``kind`` — the pricing bucket — is inherited from the root of the branch and is never
settable on a child. That is not tidiness: the pricing engine sorts every line into
parts / labor / fees, **labor is the bucket a discount may not touch**, and a
sub-category that could declare its own bucket would be a way to make labour
discountable by filing it one level down.

Deleting
--------
A node with children or products is refused rather than cascaded. Removing "Labor"
and silently taking nine rate-card entries and every proposal line that referenced
them is not a thing to do on one click; ``?reassign=<id>`` moves the contents
somewhere first, which makes the intent explicit.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models, schemas, services
from ..database import get_db
from .auth import require_perm

router = APIRouter(prefix="/catalog/custom", tags=["catalog · custom"])

# The three the product ships with. Deleting one would leave a pricing bucket with
# nowhere to file anything, so they are fixed.
ROOT_IDS = {"co-custom", "co-labor", "co-fees"}
KINDS = {"parts", "labor", "fees"}


# ── Reading ─────────────────────────────────────────────────────────────────────
def _counts(db: Session) -> dict[str, int]:
    """Products per category, in one query rather than one per node."""
    rows = db.execute(
        select(models.Product.cat, func.count(models.Product.id))
        .where(models.Product.is_company.is_(True))
        .group_by(models.Product.cat)).all()
    return {cat: n for cat, n in rows}


def _node(c: models.Category, counts: dict[str, int],
          kids: dict[str | None, list[models.Category]]) -> schemas.CustomCategoryOut:
    children = [_node(k, counts, kids) for k in kids.get(c.id, [])]
    return schemas.CustomCategoryOut(
        id=c.id, parent_id=c.parent_id, name=c.name, kind=c.kind, icon=c.icon,
        sort=c.sort, source=c.source, source_id=c.source_id,
        count=counts.get(c.id, 0),
        # What the branch holds in total, which is the number a collapsed parent
        # should show — a "Labor" node reading 0 while its children hold 14 is a
        # tree that looks broken.
        total_count=counts.get(c.id, 0) + sum(ch.total_count for ch in children),
        children=children)


@router.get("/categories", response_model=list[schemas.CustomCategoryOut])
def category_tree(db: Session = Depends(get_db)):
    """The whole tree, roots first, each node carrying its children.

    Returned nested rather than flat because every caller wants it nested and
    rebuilding a tree from a flat list is a job each of them would do differently.
    """
    all_rows = db.scalars(select(models.Category)
                          .where(models.Category.is_company.is_(True))
                          .order_by(models.Category.sort, models.Category.name)).all()
    kids: dict[str | None, list[models.Category]] = {}
    for c in all_rows:
        kids.setdefault(c.parent_id, []).append(c)
    counts = _counts(db)
    return [_node(c, counts, kids) for c in kids.get(None, [])]


@router.get("/categories/{category_id}", response_model=schemas.CustomCategoryOut)
def get_category(category_id: str, db: Session = Depends(get_db)):
    c = _load(db, category_id)
    all_rows = db.scalars(select(models.Category)
                          .where(models.Category.is_company.is_(True))
                          .order_by(models.Category.sort, models.Category.name)).all()
    kids: dict[str | None, list[models.Category]] = {}
    for row in all_rows:
        kids.setdefault(row.parent_id, []).append(row)
    return _node(c, _counts(db), kids)


# ── Writing ─────────────────────────────────────────────────────────────────────
def _load(db: Session, category_id: str) -> models.Category:
    """A node of the COMPANY tree. An AV-iQ fallback row shares the table but is not
    ours to edit — it is a cached copy of someone else's catalog."""
    c = db.get(models.Category, category_id)
    if not c or not c.is_company:
        raise HTTPException(404, f"No company category '{category_id}'.")
    return c


def _next_id(db: Session) -> str:
    """``cc-<n>``, sequential. Readable in a URL and in a proposal record, which an
    opaque uuid is not — these ids end up printed in line items people read."""
    n = db.scalar(select(func.count(models.Category.id))
                  .where(models.Category.is_company.is_(True))) or 0
    while True:
        n += 1
        candidate = f"cc-{n}"
        if not db.get(models.Category, candidate):
            return candidate


def _would_cycle(db: Session, node_id: str, new_parent_id: str) -> bool:
    """Is ``new_parent`` inside ``node``'s own subtree? Reparenting a node under its
    own descendant detaches the whole branch from the roots — it stays in the table
    and disappears from every tree walk, which reads as data loss."""
    seen = set()
    cur: str | None = new_parent_id
    while cur:
        if cur == node_id:
            return True
        if cur in seen:          # already-corrupt data must not hang the request
            return True
        seen.add(cur)
        parent = db.get(models.Category, cur)
        cur = parent.parent_id if parent else None
    return False


@router.post("/categories", response_model=schemas.CustomCategoryOut, status_code=201)
def create_category(body: schemas.CustomCategoryCreate, db: Session = Depends(get_db),
                    user: models.User = Depends(require_perm("editItems",
                                                             label="editing catalog items"))):
    """Add a tier. ``parent_id`` decides where, and the bucket comes with it."""
    if body.parent_id:
        parent = _load(db, body.parent_id)
        kind = parent.kind                       # inherited, never declared
    else:
        # A new ROOT may name its bucket, because there is nothing above it to ask.
        kind = (body.kind or "parts").lower()
        if kind not in KINDS:
            raise HTTPException(422, f"kind must be one of {sorted(KINDS)}.")
        parent = None

    if not body.name.strip():
        raise HTTPException(422, "A category needs a name.")

    sort = body.sort
    if sort is None:
        sort = (db.scalar(select(func.max(models.Category.sort))
                          .where(models.Category.parent_id == body.parent_id)) or 0) + 10

    c = models.Category(
        id=_next_id(db), parent_id=body.parent_id, name=body.name.strip(),
        kind=kind, icon=body.icon or (parent.icon if parent else ""), sort=sort,
        # Every node of this tree is company data, whatever depth it sits at.
        is_company=True, source="local")
    db.add(c)
    db.commit()
    services.forget_buckets()
    return get_category(c.id, db)


@router.patch("/categories/{category_id}", response_model=schemas.CustomCategoryOut)
def update_category(category_id: str, body: schemas.CustomCategoryUpdate,
                    db: Session = Depends(get_db),
                    user: models.User = Depends(require_perm("editItems",
                                                             label="editing catalog items"))):
    """Rename, re-icon, re-sort or move a tier.

    Moving carries the bucket with it: drag "Programming" from Labor to Fees and
    everything in it prices as a fee from then on, because that is what the move
    means. The whole subtree is restamped, or a grandchild would keep pricing
    against a branch it no longer belongs to.
    """
    c = _load(db, category_id)

    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(422, "A category needs a name.")
        c.name = body.name.strip()
    if body.icon is not None:
        c.icon = body.icon
    if body.sort is not None:
        c.sort = body.sort

    if body.parent_id is not None and body.parent_id != c.parent_id:
        if c.id in ROOT_IDS:
            raise HTTPException(409, f"'{c.name}' is a built-in root and cannot be moved.")
        if body.parent_id:
            if _would_cycle(db, c.id, body.parent_id):
                raise HTTPException(409, "That move would put the category inside itself.")
            new_parent = _load(db, body.parent_id)
            c.parent_id = new_parent.id
            _restamp_kind(db, c, new_parent.kind)
        else:
            c.parent_id = None                   # promoted to a root; keeps its bucket

    db.commit()
    services.forget_buckets()
    return get_category(c.id, db)


def _restamp_kind(db: Session, node: models.Category, kind: str) -> None:
    """Push a bucket down a whole subtree, iteratively — a deep tree would otherwise
    be one recursion per level on the request thread."""
    stack = [node]
    while stack:
        cur = stack.pop()
        cur.kind = kind
        stack.extend(db.scalars(select(models.Category)
                                .where(models.Category.parent_id == cur.id)).all())


@router.delete("/categories/{category_id}", status_code=204)
def delete_category(category_id: str, db: Session = Depends(get_db),
                    reassign: str | None = Query(None, description="move contents here first"),
                    user: models.User = Depends(require_perm("editItems",
                                                             label="editing catalog items"))):
    """Remove a tier.

    Refused while it still holds anything, unless ``reassign`` says where the
    contents should go. A cascade here would take rate-card entries and the proposal
    lines that reference them, and "I did not realise it had children" is not a
    recoverable mistake without a backup.
    """
    c = _load(db, category_id)
    if c.id in ROOT_IDS:
        raise HTTPException(409, f"'{c.name}' is a built-in category and cannot be deleted.")

    kids = db.scalars(select(models.Category)
                      .where(models.Category.parent_id == c.id)).all()
    items = db.scalars(select(models.Product).where(models.Product.cat == c.id)).all()

    if kids or items:
        if not reassign:
            raise HTTPException(
                409, f"'{c.name}' still holds {len(kids)} sub-categor"
                     f"{'y' if len(kids) == 1 else 'ies'} and {len(items)} item"
                     f"{'' if len(items) == 1 else 's'}. Pass ?reassign=<categoryId> "
                     f"to move them, or empty it first.")
        target = _load(db, reassign)
        if target.id == c.id:
            raise HTTPException(422, "Reassign target cannot be the category being deleted.")
        if _would_cycle(db, c.id, target.id):
            raise HTTPException(409, "Reassign target is inside the category being deleted.")
        for k in kids:
            k.parent_id = target.id
            _restamp_kind(db, k, target.kind)
        for it in items:
            it.cat = target.id

        # Flush the reparenting, then forget this node's loaded `children`.
        # `children` cascades all, delete-orphan — so the collection SQLAlchemy is
        # still holding would take the reassigned sub-categories down with the
        # parent on delete, despite their parent_id now pointing elsewhere. The
        # reassignment would silently destroy exactly what it was asked to save.
        db.flush()
        db.expire(c, ["children"])

    db.delete(c)
    db.commit()
    services.forget_buckets()
