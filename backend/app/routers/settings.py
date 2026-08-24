"""Settings singletons — Sales Tax, Catalog and Proposals defaults, company info,
and My Profile.

These are the house defaults a NEW proposal reads (COMPANY_TAX, CATALOG_SETTINGS,
PROPOSAL_DEFAULTS): editing them changes what the next proposal starts from, while
proposals already written keep the settings they were written with.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import constants as C
from .. import models, schemas
from ..database import get_db
from .auth import require_group
from .auth import current_user

router = APIRouter(prefix="/settings", tags=["settings"])

_ALLOWED = {"company", "company_tax", "catalog_settings", "proposal_defaults"}


def _get(db: Session, key: str) -> dict:
    cfg = db.get(models.Config, key)
    if not cfg:
        raise HTTPException(404, f"No '{key}' config")
    return cfg.value


def _put(db: Session, key: str, value: dict) -> dict:
    cfg = db.get(models.Config, key)
    if cfg:
        cfg.value = value
    else:
        db.add(models.Config(key=key, value=value))
    db.commit()
    return value


@router.get("/tax")
def get_tax(db: Session = Depends(get_db)):
    return _get(db, "company_tax")


@router.put("/tax")
def set_tax(body: schemas.ConfigUpdate, db: Session = Depends(get_db),
            user: models.User = Depends(require_group("Manager", label="company settings"))):
    v = body.value
    if v.get("basis") and v["basis"] not in {"client", "company", "manual"}:
        raise HTTPException(422, "basis must be client | company | manual")
    return _put(db, "company_tax", v)


@router.get("/catalog")
def get_catalog_settings(db: Session = Depends(get_db)):
    return _get(db, "catalog_settings")


@router.put("/catalog")
def set_catalog_settings(body: schemas.ConfigUpdate, db: Session = Depends(get_db),
                         user: models.User = Depends(require_group("Manager", label="company settings"))):
    v = body.value
    if v.get("sellBasis") and v["sellBasis"] not in {"msrp", "markup"}:
        raise HTTPException(422, "sellBasis must be msrp | markup")
    return _put(db, "catalog_settings", v)


@router.get("/proposals")
def get_proposal_defaults(db: Session = Depends(get_db)):
    return _get(db, "proposal_defaults")


@router.put("/proposals")
def set_proposal_defaults(body: schemas.ConfigUpdate, db: Session = Depends(get_db),
                          user: models.User = Depends(require_group("Manager", label="company settings"))):
    v = body.value
    if v.get("expiry") and v["expiry"] not in {o["id"] for o in C.EXPIRY_OPTIONS}:
        raise HTTPException(422, "expiry must be an EXPIRY_OPTIONS id")
    return _put(db, "proposal_defaults", v)


@router.get("/company")
def get_company(db: Session = Depends(get_db)):
    return _get(db, "company")


@router.put("/company")
def set_company(body: schemas.ConfigUpdate, db: Session = Depends(get_db),
                user: models.User = Depends(require_group("Manager", label="company settings"))):
    return _put(db, "company", body.value)


# ── My Profile ──────────────────────────────────────────────────────────────────
@router.get("/profile", response_model=schemas.UserOut)
def get_profile(db: Session = Depends(get_db), user: models.User = Depends(current_user)):
    from .users import _serialize_user
    return _serialize_user(db, user)


@router.put("/profile", response_model=schemas.UserOut)
def update_profile(body: schemas.ProfileUpdate, db: Session = Depends(get_db),
                   user: models.User = Depends(current_user)):
    data = body.model_dump(exclude_unset=True)
    if "first" in data or "last" in data:
        first = data.pop("first", None)
        last = data.pop("last", None)
        name = f"{first if first is not None else user.name.split(' ')[0]} " \
               f"{last if last is not None else ' '.join(user.name.split(' ')[1:])}".strip()
        user.name = name
    if data.get("email"):
        user.email = str(data["email"])
    for field in ("title", "mobile", "office", "tz"):
        if field in data and data[field] is not None:
            setattr(user, field, data[field])
    db.commit()
    db.refresh(user)
    from .users import _serialize_user
    return _serialize_user(db, user)
