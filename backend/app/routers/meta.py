"""Reference data — the fixed vocabularies the UI builds its menus from, plus the
cover-image library. All read-only.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import constants as C
from .. import models, schemas
from ..database import get_db

router = APIRouter(prefix="/meta", tags=["meta"])


@router.get("")
def all_meta():
    """One call that returns every reference list a client needs to render menus."""
    return {
        "roles": C.ROLES,
        "userStatuses": C.USER_STATUSES,
        "userGroups": C.USER_GROUPS,
        "roleToGroup": C.ROLE_TO_GROUP,
        "permGroups": C.PERM_GROUPS,
        "groupSuggested": C.GROUP_SUGGESTED,
        "proposalStatus": C.PROPOSAL_STATUS,
        "proposalTabs": C.PROPOSAL_TABS,
        "proposalSorts": C.PROPOSAL_SORTS,
        "expiryOptions": C.EXPIRY_OPTIONS,
        "areaPresets": C.AREA_PRESETS,
        "milestones": C.MILESTONES,
        "settingsSections": C.SETTINGS_SECTIONS,
        "taxBases": C.TAX_BASES,
        "pdfSizes": C.PDF_SIZES,
        "timeZones": C.TIME_ZONES,
        "industries": C.INDUSTRIES,
        "industryRanks": C.INDUSTRY_RANKS,
        "priceBands": C.PRICE_BANDS,
        "stock": C.STOCK,
        "countries": C.COUNTRIES,
        "usStates": C.US_STATES,
        "itemVisibility": C.ITEM_VISIBILITY,
        "proposalVisibility": C.PROPOSAL_VISIBILITY,
        "company": C.COMPANY,
        "priceCategories": [
            {"id": "parts", "label": "Parts", "discountable": True},
            {"id": "labor", "label": "Labor", "discountable": False},
            {"id": "fees", "label": "Fees", "discountable": True},
        ],
    }


@router.get("/expiry-options")
def expiry_options():
    return C.EXPIRY_OPTIONS


@router.get("/area-presets")
def area_presets():
    return C.AREA_PRESETS


@router.get("/proposal-status")
def proposal_status():
    return C.PROPOSAL_STATUS


@router.get("/defaults")
def rich_defaults():
    """The house rich-text description and standard terms a new proposal starts from."""
    return {"description": C.DEFAULT_DESCRIPTION, "terms": C.DEFAULT_TERMS}


@router.get("/cover-images", response_model=list[schemas.CoverImageOut])
def cover_images(client: str | None = None, db: Session = Depends(get_db)):
    """The dealer's cover library + licensed stock. ``client`` filters to images
    previously used for that client (fills the "Previously used" group)."""
    imgs = db.scalars(select(models.CoverImage)).all()
    if client:
        imgs = [i for i in imgs if i.client == client]
    return imgs
