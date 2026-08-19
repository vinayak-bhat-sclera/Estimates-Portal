"""Session / auth.

The prototype has no real authentication — a session is just "who is signed in"
(``session.user``), defaulting to ME. This mirrors that: sign in by email to pick
the acting user, and a dependency exposes the current user to other routers. It is
a stand-in for real auth, not a substitute — wire in tokens/OIDC for production.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import constants as C
from .. import models, schemas
from ..database import get_db

router = APIRouter(prefix="/auth", tags=["auth"])

# A single-process "signed in as" pointer. Real deployments carry this in a token.
_session: dict[str, str | None] = {"email": None}


def current_user(
    db: Session = Depends(get_db),
    x_user_email: str | None = Header(None, description="override the acting user"),
) -> models.User:
    """The acting user: an explicit X-User-Email header, else the signed-in session,
    else the default ME account."""
    email = x_user_email or _session["email"]
    user = None
    if email:
        user = db.scalar(select(models.User).where(models.User.email == email))
    if not user:
        user = db.scalar(select(models.User).where(models.User.name == C.ME))
    if not user:
        user = db.scalar(select(models.User))
    if not user:
        raise HTTPException(401, "No users provisioned")
    return user


@router.post("/login", response_model=schemas.SessionOut)
def login(body: schemas.LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(models.User).where(models.User.email == str(body.email)))
    if not user:
        raise HTTPException(404, "No account with that email")
    if user.status == "Suspended":
        raise HTTPException(403, "This account is suspended")
    _session["email"] = user.email
    user.last = "Just now"
    db.commit()
    from .users import _serialize_user
    return schemas.SessionOut(user=_serialize_user(db, user), authenticated=True)


@router.post("/logout", response_model=schemas.SessionOut)
def logout():
    _session["email"] = None
    return schemas.SessionOut(user=None, authenticated=False)


@router.get("/session", response_model=schemas.SessionOut)
def session(db: Session = Depends(get_db), user: models.User = Depends(current_user)):
    from .users import _serialize_user
    return schemas.SessionOut(user=_serialize_user(db, user),
                              authenticated=_session["email"] is not None)
