"""Authentication: real sign-in, session tokens, and the permission gates.

Two modes, one switch
---------------------
``settings.auth_required`` decides whether any of this says no.

**Off (the default).** The prototype's behaviour: any password opens a known account,
an unknown address joins the directory as it always did, endpoints answer without a
token, and a group's permissions are displayed but never enforced. A token is still
issued and still used, so the history log knows who did what — that part costs
nothing and is worth keeping.

**On.** ``POST /auth/login`` verifies the password against the ``users`` table, every
endpoint demands a bearer token, and a group that cannot edit proposals is refused.

The machinery below is the same in both modes. Only the refusals differ, which is why
turning it on is one environment variable rather than a rewrite.

Permissions
-----------
Permissions live per **group**, not per person — a user has a group and the group has
the set. That was already the model; this file is where it starts being enforced
rather than merely displayed. ``require_perm`` is the dependency the write endpoints
hang off, and ``visible_proposal_owner`` is how ``propVis`` narrows a list.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session as OrmSession

from .. import constants as C
from .. import models, records, schemas, security
from ..config import settings
from ..database import get_db

router = APIRouter(prefix="/auth", tags=["auth"])

_UNAUTHENTICATED = HTTPException(
    status.HTTP_401_UNAUTHORIZED,
    "Sign in to continue.",
    headers={"WWW-Authenticate": "Bearer"},
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes for aware ones. Comparing the two raises."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _bearer(header: str | None) -> str | None:
    if not header:
        return None
    parts = header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip() or None


# ── Who is calling ──────────────────────────────────────────────────────────────
def _fallback_user(db: OrmSession, email: str | None) -> models.User:
    """Who a caller is when they have not proved anything.

    Only reachable with ``auth_required`` off, where it restores exactly what the
    prototype did: the header names the acting user, and failing that it is the
    default account. With the switch on this refuses instead, because a header that
    names a user without proving it is not authentication — it is a suggestion.
    """
    if settings.auth_required:
        raise _UNAUTHENTICATED
    user = None
    if email:
        user = db.scalar(select(models.User).where(models.User.email == email.lower()))
    if not user:
        user = db.scalar(select(models.User).where(models.User.name == C.ME))
    if not user:
        user = db.scalar(select(models.User).order_by(models.User.id))
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "No users provisioned.")
    return user


def current_user(
    db: OrmSession = Depends(get_db),
    authorization: str | None = Header(None),
    x_user_email: str | None = Header(None, description="acting user when auth is not required"),
) -> models.User:
    """Who is calling.

    With ``auth_required`` on this is the only way to be someone, and a missing or
    rejected token is a 401. With it off the token is still preferred — it is how
    attribution keeps working — but a caller without one falls back to the
    ``X-User-Email`` header and then to the default account, so curl, Swagger and the
    prototype's own sign-in all keep working.

    An expired session is deleted on the way past rather than left to be swept later:
    the request that discovers it is the cheapest place to clean it up.
    """
    token = _bearer(authorization)
    if not token:
        return _fallback_user(db, x_user_email)

    row = db.scalar(select(models.Session)
                    .where(models.Session.token_hash == security.token_digest(token)))
    if not row:
        return _fallback_user(db, x_user_email)

    now = _utcnow()
    if _as_utc(row.expires_at) <= now:
        db.delete(row)
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your session has expired. Sign in again.",
                            headers={"WWW-Authenticate": "Bearer"})

    user = row.user
    if not user or user.status == "Suspended":
        # Suspending an account has to end its sessions, or it suspends nothing.
        db.delete(row)
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is suspended.")

    row.last_seen = now
    db.commit()
    return user


def user_group(user: models.User) -> str:
    """The group whose permission set applies to this person."""
    return records.user_group(user.role)


def perms_for(db: OrmSession, user: models.User) -> dict:
    gid = user_group(user)
    gp = db.get(models.GroupPerm, gid)
    return gp.perms if gp and gp.perms else records.default_group_perms(gid)


def require_perm(key: str, *, label: str | None = None):
    """A dependency that refuses the request unless the caller's GROUP allows it.

    Returns the user, so an endpoint can depend on this instead of ``current_user``
    and still know who is calling — one dependency rather than two, and no way to
    accidentally check the permission of someone other than the actor.
    """
    def _guard(db: OrmSession = Depends(get_db),
               user: models.User = Depends(current_user)) -> models.User:
        if not settings.auth_required:
            return user          # permissions are shown, not enforced — see the header
        if not perms_for(db, user).get(key):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Your user group ({user_group(user)}) does not allow "
                f"{label or key}.")
        return user
    return _guard


def require_group(*groups: str, label: str = "this"):
    """For the settings sections that have no permission row of their own. The
    prototype's Settings page is one scrolling page with no per-section toggle, so
    the only honest gate is the group itself."""
    allowed = set(groups)

    def _guard(user: models.User = Depends(current_user)) -> models.User:
        if not settings.auth_required:
            return user
        if user_group(user) not in allowed:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Only {' or '.join(sorted(allowed))} may change {label}.")
        return user
    return _guard


def restricted_to_own(db: OrmSession, user: models.User) -> str | None:
    """The owner name a caller is confined to, or None for "everything".

    ``propVis`` is a choice, not a toggle: "All Proposals" or "Only Those Linked to
    User". Returning the name rather than a boolean keeps the decision here instead
    of repeated at every call site.
    """
    if not settings.auth_required:
        return None              # everyone sees everything, as the prototype did
    if perms_for(db, user).get("propVis") == "Only Those Linked to User":
        return user.name
    return None


# ── Sign in / out ───────────────────────────────────────────────────────────────
def _issue(db: OrmSession, user: models.User) -> tuple[str, datetime]:
    token = security.new_token()
    expires = _utcnow() + timedelta(hours=settings.session_ttl_hours)
    db.add(models.Session(token_hash=security.token_digest(token),
                          user_id=user.id, expires_at=expires))
    # Opportunistic sweep. Expired rows are dead weight and, left in the table, make
    # "who is signed in" unanswerable.
    db.execute(delete(models.Session).where(models.Session.expires_at <= _utcnow()))
    return token, expires


@router.post("/login", response_model=schemas.LoginOut)
def login(body: schemas.LoginRequest, db: OrmSession = Depends(get_db)):
    """Sign in and issue a session token.

    With ``auth_required`` ON the password is verified, and one message covers both
    "no such account" and "wrong password" — told apart, the pair is an oracle for
    which addresses have accounts here.

    With it OFF this is the prototype's front door again: any password opens a known
    account, and an unknown address joins the directory as a Member, which is what it
    always did. A token is issued either way, because that is what lets the history
    log record who made a change rather than guessing.
    """
    email = str(body.email).lower()
    user = db.scalar(select(models.User).where(models.User.email == email))

    if settings.auth_required:
        if not user or not security.verify_password(body.password, user.password_hash):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That email and password do not match.")
    elif not user:
        # The prototype put every new address in the directory so the topbar avatar,
        # the Users table and the "(you)" marker all had a real record to point at.
        user = models.User(name=(body.name or "").strip() or records.name_from_email(email),
                           email=email, role="Member", status="Active", last="Just now")
        db.add(user)
        db.flush()

    if user.status == "Suspended":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is suspended.")

    token, expires = _issue(db, user)
    user.last = "Just now"
    if user.status == "Invited":
        user.status = "Active"          # accepting the invitation IS signing in
    db.commit()

    from .users import _serialize_user
    return schemas.LoginOut(token=token, expires_at=expires,
                            user=_serialize_user(db, user),
                            perms=perms_for(db, user), group=user_group(user))


@router.post("/logout", status_code=204)
def logout(db: OrmSession = Depends(get_db), authorization: str | None = Header(None)):
    """Revoke this token. Idempotent — signing out twice is not an error, and a
    client that has lost its token should not be told whether it was still valid."""
    token = _bearer(authorization)
    if token:
        db.execute(delete(models.Session)
                   .where(models.Session.token_hash == security.token_digest(token)))
        db.commit()


@router.get("/session", response_model=schemas.LoginOut)
def session(db: OrmSession = Depends(get_db), user: models.User = Depends(current_user)):
    """Who this token belongs to, and what their group allows. No token is returned —
    the client already holds the only copy."""
    from .users import _serialize_user
    return schemas.LoginOut(token="", expires_at=None, user=_serialize_user(db, user),
                            perms=perms_for(db, user), group=user_group(user))


@router.post("/password", response_model=schemas.LoginOut)
def change_password(body: schemas.PasswordChange, db: OrmSession = Depends(get_db),
                    user: models.User = Depends(current_user)):
    """Change your own password.

    The current one is required even though the caller is already authenticated: a
    borrowed, unlocked browser should not be enough to lock the owner out of their
    own account. Every OTHER session is revoked afterwards, which is the whole point
    of changing a password you think someone else has.
    """
    if not security.verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your current password is not correct.")
    if len(body.new_password) < 8:
        raise HTTPException(422, "Use at least 8 characters.")

    user.password_hash = security.hash_password(body.new_password)
    user.password_set_at = _utcnow()
    db.execute(delete(models.Session).where(models.Session.user_id == user.id))
    token, expires = _issue(db, user)
    db.commit()
    # The caller keeps working: their old token was just revoked with the rest, so a
    # fresh one comes back with the response rather than bouncing them to sign-in.
    from .users import _serialize_user
    return schemas.LoginOut(token=token, expires_at=expires, user=_serialize_user(db, user),
                            perms=perms_for(db, user), group=user_group(user))
