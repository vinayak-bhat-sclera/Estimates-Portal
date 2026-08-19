"""Populate an empty database from the prototype's seed constants."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import constants as C
from . import models, seed_data as S
from .records import blank_proposal, default_group_perms, make_area, make_item, new_option


def _client_name(c: dict) -> str:
    if c["kind"] == "company":
        return c.get("company") or "Unnamed company"
    return f"{c.get('first', '')} {c.get('last', '')}".strip() or c.get("company") or "Unnamed client"


def _cover_for_client(client_id: str) -> str | None:
    for img in S.COVER_IMAGES:
        if img.get("client") == client_id:
            return img["id"]
    return None


def _site_for(client_id: str, title: str) -> str | None:
    """Match a location by street mentioned in the title, else the client's default."""
    locs = [l for l in S.LOCATIONS if l["client"] == client_id]
    low = (title or "").lower()
    for l in locs:
        if l["street"] and l["street"].lower() in low:
            return l["id"]
    for l in locs:
        if l.get("def_location"):
            return l["id"]
    return locs[0]["id"] if locs else None


def _build_record(row: dict) -> dict:
    """Materialise a proposal's builder record (buildProposalRecord)."""
    rec = blank_proposal(owner=row["owner"])
    client = next((c for c in S.CLIENTS if _client_name(c) == row["customer"]), None)
    if client:
        rec["client"] = client["id"]
        rec["location"] = _site_for(client["id"], row.get("title", ""))
        rec["cover"] = _cover_for_client(client["id"])

    if row["id"] == C.WORKED_PROPOSAL_ID:
        areas = []
        for section in S.WORKED_SECTIONS:
            items = [make_item(it["p"], it["qty"], it["sell"]) for it in section["items"]]
            areas.append(make_area(section["name"], items))
        rec["areas"] = areas
        # The worked example taxes all three buckets at its own rate (see PROPOSAL).
        rec["pricing"]["tax"]["rate"] = S.WORKED_TAX_RATE
        rec["pricing"]["tax"]["on"] = {"parts": True, "labor": True, "fees": True}
    # Other rows keep empty areas — the prototype treats #328 as the only worked one.

    # Opening history entry so the builder's History dialog is never empty.
    rec["history"] = [
        {"event": "Created", "who": row["owner"], "at": (row.get("created", "") + "T09:00")},
    ]
    return rec


def seed_all(db: Session) -> None:
    # Categories: company first, then AV-iQ seed.
    for i, cat in enumerate(S.COMPANY_CATEGORIES):
        db.add(models.Category(id=cat["id"], name=cat["name"], icon=cat["icon"],
                               is_company=True, sort=i))
    for i, cat in enumerate(S.AVIQ_CATEGORIES):
        db.add(models.Category(id=cat["id"], name=cat["name"], icon=cat["icon"],
                               count=cat["count"], is_company=False, sort=100 + i))

    # Products: AV-iQ seed + company catalog.
    for p in S.PRODUCTS:
        db.add(models.Product(
            id=p["id"], cat=p["cat"], mfr=p["mfr"], name=p["name"], sku=p["sku"],
            price=p.get("price"), msrp=p.get("msrp"), cost=p.get("cost"),
            stock=p.get("stock", "in"), qty=p.get("qty", 0), icon=p.get("icon", ""),
            lead=p.get("lead", ""), is_company=False))
    for p in S.COMPANY_PRODUCTS:
        db.add(models.Product(
            id=p["id"], cat=p["cat"], mfr=p["mfr"], name=p["name"], sku=p["sku"],
            price=p.get("price"), msrp=p.get("price"), icon=p.get("icon", ""),
            blurb=p.get("blurb", ""), is_company=True, stock="in"))

    # Suppliers.
    for i, s in enumerate(S.SUPPLIERS):
        db.add(models.Supplier(name=s["n"], api=s.get("api"), level=s.get("level"),
                               updated=s.get("updated"), pending=bool(s.get("pending")), sort=i))

    # Clients + locations.
    for c in S.CLIENTS:
        db.add(models.Client(id=c["id"], kind=c["kind"], first=c.get("first", ""),
                             last=c.get("last", ""), company=c.get("company", ""),
                             email=c.get("email", ""), phone=c.get("phone", "")))
    for l in S.LOCATIONS:
        db.add(models.Location(id=l["id"], client=l["client"], street=l["street"],
                               suite=l.get("suite", ""), city=l["city"], state=l["state"],
                               country=l["country"], postal=l["postal"],
                               def_location=l["def_location"], def_billing=l["def_billing"]))

    # Cover images (dealer library + licensed stock).
    for img in S.COVER_IMAGES:
        db.add(models.CoverImage(id=img["id"], label=img["label"], hue=img["hue"],
                                 mark=img.get("mark"), client=img.get("client"), stock=False))
    for img in S.STOCK_IMAGES:
        db.add(models.CoverImage(id=img["id"], label=img["label"], hue=img["hue"],
                                 mark=img.get("mark"), stock=True))

    # Users — props (owned-proposal count) computed from the index.
    owned = {}
    for row in S.PROPOSALS:
        owned[row["owner"]] = owned.get(row["owner"], 0) + 1
    for u in S.USERS:
        db.add(models.User(name=u["n"], email=u["e"], role=u["r"], status=u["s"],
                           last=u["last"], avatar=u.get("av", "")))

    # Group permission sets (materialised from the shipped defaults).
    for gid in C.GROUP_IDS:
        db.add(models.GroupPerm(group=gid, perms=default_group_perms(gid)))

    # Settings singletons.
    db.add(models.Config(key="company", value=C.COMPANY))
    db.add(models.Config(key="company_tax", value=C.COMPANY_TAX))
    db.add(models.Config(key="catalog_settings", value=C.CATALOG_SETTINGS))
    db.add(models.Config(key="proposal_defaults", value=C.PROPOSAL_DEFAULTS))

    # Proposals index + materialised records.
    for row in S.PROPOSALS:
        db.add(models.Proposal(
            id=row["id"], title=row["title"], customer=row["customer"], owner=row["owner"],
            status=row["status"], value=row.get("value"), created=row.get("created"),
            submitted=row.get("submitted"), accepted=row.get("accepted"),
            on=row.get("on"), mod=row.get("mod", ""), record=_build_record(row)))

    db.commit()


def is_empty(db: Session) -> bool:
    return db.scalar(select(models.Proposal.id).limit(1)) is None
