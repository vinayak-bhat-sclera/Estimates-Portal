"""Settings › Users, User Groups and the permission model.

Permissions live per GROUP, not per person (the prototype's single source of truth):
a user has a group, the group has the permission set. The legacy role×permission
matrix (PERMS) is exposed read-only for the #/permissions view.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import constants as C
from .. import models, records, schemas
from ..database import get_db
from .auth import require_group

router = APIRouter(tags=["settings · users"])


def _owned(db: Session, name: str) -> int:
    return len(db.scalars(select(models.Proposal.id).where(models.Proposal.owner == name)).all())


def _serialize_user(db: Session, u: models.User) -> schemas.UserOut:
    out = schemas.UserOut.model_validate(u)
    out.group = records.user_group(u.role)
    out.props = _owned(db, u.name)
    return out


# ── Users ───────────────────────────────────────────────────────────────────────
@router.get("/users", response_model=list[schemas.UserOut])
def list_users(db: Session = Depends(get_db)):
    return [_serialize_user(db, u) for u in db.scalars(select(models.User)).all()]


@router.put("/users/sync")
def sync_users(body: list[dict], db: Session = Depends(get_db),
               user: models.User = Depends(require_group("Manager", label="users and groups"))):
    """Mirror the frontend directory: upsert by email, delete users no longer present."""
    emails = set()
    for row in body:
        email = (row.get("email") or row.get("e") or "").strip()
        if not email:
            continue
        emails.add(email.lower())
        u = db.scalar(select(models.User).where(models.User.email == email))
        if not u:
            u = models.User(email=email, name=row.get("name") or row.get("n") or email)
            db.add(u)
        u.name = row.get("name") or row.get("n") or u.name
        u.role = row.get("role") or row.get("r") or u.role
        u.status = row.get("status") or row.get("s") or u.status
        u.last = row.get("last", u.last)
        u.avatar = row.get("avatar") or row.get("av") or u.avatar
    for u in db.scalars(select(models.User)).all():
        if u.email.lower() not in emails:
            db.delete(u)
    db.commit()
    return {"synced": len(emails)}


@router.get("/users/{user_id}", response_model=schemas.UserOut)
def get_user(user_id: int, db: Session = Depends(get_db)):
    u = db.get(models.User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    return _serialize_user(db, u)


@router.post("/users", response_model=schemas.UserOut, status_code=201)
def invite_user(body: schemas.UserCreate, db: Session = Depends(get_db),
                user: models.User = Depends(require_group("Manager", label="users and groups"))):
    if body.role not in C.ROLES and body.role not in C.GROUP_IDS:
        raise HTTPException(422, f"Unknown role/group '{body.role}'")
    if db.scalar(select(models.User).where(models.User.email == str(body.email))):
        raise HTTPException(409, "A user with that email already exists")
    u = models.User(name=body.name, email=str(body.email), role=body.role,
                    status=body.status or "Invited", last="Never")
    db.add(u)
    db.commit()
    db.refresh(u)
    return _serialize_user(db, u)


@router.patch("/users/{user_id}", response_model=schemas.UserOut)
def update_user(user_id: int, body: schemas.UserUpdate, db: Session = Depends(get_db),
                user: models.User = Depends(require_group("Manager", label="users and groups"))):
    u = db.get(models.User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    data = body.model_dump(exclude_unset=True)
    if "email" in data and data["email"] is not None:
        data["email"] = str(data["email"])
    for field, value in data.items():
        setattr(u, field, value)
    db.commit()
    db.refresh(u)
    return _serialize_user(db, u)


@router.post("/users/{user_id}/group", response_model=schemas.UserOut)
def change_group(user_id: int, group: str, db: Session = Depends(get_db),
                 user: models.User = Depends(require_group("Manager", label="users and groups"))):
    """Change a user's group (Change User Group dialog). Stored on ``role``."""
    if group not in C.GROUP_IDS:
        raise HTTPException(422, f"Unknown group '{group}'")
    u = db.get(models.User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    u.role = group
    db.commit()
    db.refresh(u)
    return _serialize_user(db, u)


@router.delete("/users/{user_id}", status_code=204)
def delete_user(user_id: int, db: Session = Depends(get_db),
                user: models.User = Depends(require_group("Manager", label="users and groups"))):
    u = db.get(models.User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    db.delete(u)
    db.commit()


# ── User groups & permissions ───────────────────────────────────────────────────
def _group_out(db: Session, gid: str) -> schemas.GroupPermOut:
    gp = db.get(models.GroupPerm, gid)
    perms = gp.perms if gp else records.default_group_perms(gid)
    desc = next((g["desc"] for g in C.USER_GROUPS if g["id"] == gid), "")
    default = records.default_group_perms(gid)
    customized = any(str(perms.get(k)) != str(default.get(k)) for k in records.PERM_KEYS)
    members = len([u for u in db.scalars(select(models.User)).all()
                   if records.user_group(u.role) == gid])
    return schemas.GroupPermOut(group=gid, desc=desc, perms=perms,
                                counts=records.count_perms(perms),
                                customized=customized, members=members)


@router.get("/groups", response_model=list[schemas.GroupPermOut])
def list_groups(db: Session = Depends(get_db)):
    return [_group_out(db, gid) for gid in C.GROUP_IDS]


@router.get("/groups/{group}", response_model=schemas.GroupPermOut)
def get_group(group: str, db: Session = Depends(get_db)):
    if group not in C.GROUP_IDS:
        raise HTTPException(404, "Group not found")
    return _group_out(db, group)


@router.put("/groups/{group}/perms", response_model=schemas.GroupPermOut)
def set_group_perms(group: str, body: schemas.GroupPermUpdate, db: Session = Depends(get_db),
                    user: models.User = Depends(require_group("Manager", label="users and groups"))):
    """Replace a group's permission set. The two invariants (locked rows on, a child
    off while its parent is off) are enforced by ``normalise_perms``."""
    if group not in C.GROUP_IDS:
        raise HTTPException(404, "Group not found")
    perms = records.normalise_perms(dict(body.perms))
    gp = db.get(models.GroupPerm, group)
    if gp:
        gp.perms = perms
    else:
        db.add(models.GroupPerm(group=group, perms=perms))
    db.commit()
    return _group_out(db, group)


@router.post("/groups/{group}/restore", response_model=schemas.GroupPermOut)
def restore_group_defaults(group: str, db: Session = Depends(get_db),
                           user: models.User = Depends(require_group("Manager", label="users and groups"))):
    if group not in C.GROUP_IDS:
        raise HTTPException(404, "Group not found")
    gp = db.get(models.GroupPerm, group)
    defaults = records.default_group_perms(group)
    if gp:
        gp.perms = defaults
    else:
        db.add(models.GroupPerm(group=group, perms=defaults))
    db.commit()
    return _group_out(db, group)


@router.get("/permissions/matrix")
def permission_matrix():
    """The legacy role×permission matrix (PERMS) behind the #/permissions view."""
    return {"roles": C.ROLES, "groups": C.PERMS}
