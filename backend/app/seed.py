"""Populate an empty database from the prototype's seed constants."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import constants as C
from . import models, seed_data as S
from .config import settings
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
    """Populate an empty database.

    NOTHING FROM AV-iQ IS SEEDED. Their categories and products are fetched live on
    every request and never stored — see ``aviq.py``. The two tables here hold the
    company's own catalog and nothing else: the category tree, and the Custom Parts /
    Labor / Fees items filed in it.

    What a proposal needs from an AV-iQ product after it has been quoted travels on
    the line itself, as a catalog snapshot — see ``services.stamp_snapshots``. That is
    what lets a proposal keep its prices and its margin when the item is renamed,
    repriced or withdrawn, and it is why nothing has to be kept here to make the
    existing proposals total correctly.
    """
    # The company category tree. Its roots and their pricing buckets are the ones
    # seed_custom_catalog() guarantees, so this only fills in name and icon.
    for i, cat in enumerate(S.COMPANY_CATEGORIES):
        db.add(models.Category(id=cat["id"], name=cat["name"], icon=cat["icon"],
                               is_company=True, sort=i, source="local"))

    # The company's own items. AV-iQ's are deliberately absent.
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


# The three roots the product ships with, and the pricing bucket each one carries.
CUSTOM_ROOTS = [
    ("co-custom", "Custom Parts", "parts", "ic-rack", 10),
    ("co-labor",  "Labor",        "labor", "ic-settings", 20),
    ("co-fees",   "Fees",         "fees",  "ic-doc", 30),
]


def seed_custom_catalog(db: Session) -> int:
    """Make sure the company catalog roots exist and carry their pricing bucket.

    Idempotent and additive: it only inserts roots that are missing, so it can run on
    every startup without touching a tree someone has since built out. The bucket is
    fixed here rather than inferred from the id, because ids stop being meaningful the
    moment a tier is added below one.
    """
    made = 0
    for cid, name, kind, icon, sort in CUSTOM_ROOTS:
        row = db.get(models.Category, cid)
        if row is not None:
            # Already there from the original seed — just make sure it carries the
            # tree columns, which rows written before the merge do not.
            if not row.kind or row.kind == "parts" and kind != "parts":
                row.kind = kind
            row.is_company = True
            continue
        db.add(models.Category(id=cid, parent_id=None, name=name, kind=kind,
                               icon=icon, sort=sort, is_company=True, source="local"))
        made += 1
    if made:
        db.commit()
    return made


def seed_passwords(db: Session) -> int:
    """Give seeded accounts a password so the demo data can be signed into.

    DEVELOPMENT ONLY, and narrow on purpose: it only ever touches rows whose
    ``password_hash`` is empty, so it can never overwrite one a person has set. Turn
    ``ESTIMATES_SEED_PASSWORDS`` off and accounts arrive with no password, which
    means they cannot be signed into until one is set — the correct production
    behaviour, and the reason this is a flag rather than a fixture.
    """
    if not settings.seed_passwords or not settings.seed_password:
        return 0
    from . import security
    n = 0
    for u in db.scalars(select(models.User)).all():
        if not u.password_hash:
            u.password_hash = security.hash_password(settings.seed_password)
            n += 1
    if n:
        db.commit()
    return n


def is_empty(db: Session) -> bool:
    return db.scalar(select(models.Proposal.id).limit(1)) is None
