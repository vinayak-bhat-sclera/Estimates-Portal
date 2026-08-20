"""SQLAlchemy ORM models.

The prototype names its backend seams as data constants (see the header comment of
Estimates.html): PRODUCTS, CATEGORIES, PROPOSALS/PROPOSAL, CLIENTS, LOCATIONS,
USERS, PERM_GROUPS, COMPANY_TAX, CATALOG_SETTINGS, PROPOSAL_DEFAULTS. Each becomes
a table here. Deeply-nested proposal builder records (areas -> options -> items ->
children, pricing, history) are stored as a JSON ``record`` column on Proposal —
this mirrors the prototype's ``PROPOSAL_RECORDS`` map, which holds exactly that
object shape and edits it in place.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ═══════════════════════════════════════════════════════════════════════════════
# CATALOG
# ═══════════════════════════════════════════════════════════════════════════════
class Category(Base):
    """Company (``co-*``) and AV-iQ seed categories. ``count`` is the marketing
    tally the landing page shows; company categories compute it from products."""
    __tablename__ = "categories"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    icon: Mapped[str] = mapped_column(String, default="")
    count: Mapped[int] = mapped_column(Integer, default=0)
    is_company: Mapped[bool] = mapped_column(Boolean, default=False)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Product(Base):
    """A catalog line. Company items (Custom Parts / Labor / Fees) and the AV-iQ
    seed demo products share this table; ``cat`` decides the pricing bucket."""
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    cat: Mapped[str] = mapped_column(String, index=True)
    mfr: Mapped[str] = mapped_column(String, default="")
    name: Mapped[str] = mapped_column(String, default="")
    sku: Mapped[str] = mapped_column(String, default="")
    price: Mapped[float | None] = mapped_column(Float, nullable=True)   # MSRP / list
    msrp: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    stock: Mapped[str] = mapped_column(String, default="in")           # in|low|out|disc
    qty: Mapped[int] = mapped_column(Integer, default=0)               # inventory on hand
    icon: Mapped[str] = mapped_column(String, default="")
    lead: Mapped[str] = mapped_column(String, default="")
    blurb: Mapped[str] = mapped_column(Text, default="")
    is_company: Mapped[bool] = mapped_column(Boolean, default=False)
    specs: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    api: Mapped[str | None] = mapped_column(String, nullable=True)     # API account code
    level: Mapped[str | None] = mapped_column(String, nullable=True)   # price tier granted
    updated: Mapped[str | None] = mapped_column(String, nullable=True)
    pending: Mapped[bool] = mapped_column(Boolean, default=False)
    sort: Mapped[int] = mapped_column(Integer, default=0)


# ═══════════════════════════════════════════════════════════════════════════════
# CLIENTS & LOCATIONS
# ═══════════════════════════════════════════════════════════════════════════════
class Client(Base):
    __tablename__ = "clients"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, default="person")        # person|company
    first: Mapped[str] = mapped_column(String, default="")
    last: Mapped[str] = mapped_column(String, default="")
    company: Mapped[str] = mapped_column(String, default="")
    email: Mapped[str] = mapped_column(String, default="")
    phone: Mapped[str] = mapped_column(String, default="")
    cc_proposals: Mapped[str] = mapped_column(String, default="")
    cc_invoices: Mapped[str] = mapped_column(String, default="")

    locations: Mapped[list["Location"]] = relationship(
        back_populates="client_rel", cascade="all, delete-orphan"
    )


class Location(Base):
    __tablename__ = "locations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    client: Mapped[str] = mapped_column(ForeignKey("clients.id"), index=True)
    street: Mapped[str] = mapped_column(String, default="")
    suite: Mapped[str] = mapped_column(String, default="")
    city: Mapped[str] = mapped_column(String, default="")
    state: Mapped[str] = mapped_column(String, default="")
    country: Mapped[str] = mapped_column(String, default="United States")
    postal: Mapped[str] = mapped_column(String, default="")
    def_location: Mapped[bool] = mapped_column(Boolean, default=False)
    def_billing: Mapped[bool] = mapped_column(Boolean, default=False)

    client_rel: Mapped[Client] = relationship(back_populates="locations")


class CoverImage(Base):
    __tablename__ = "cover_images"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    label: Mapped[str] = mapped_column(String, default="")
    hue: Mapped[int] = mapped_column(Integer, default=210)
    mark: Mapped[str | None] = mapped_column(String, nullable=True)    # e.g. 'ring'
    client: Mapped[str | None] = mapped_column(String, nullable=True)  # previously used for
    stock: Mapped[bool] = mapped_column(Boolean, default=False)        # licensed stock vs upload
    src: Mapped[str | None] = mapped_column(Text, nullable=True)       # uploaded/pasted data URI


# ═══════════════════════════════════════════════════════════════════════════════
# PROPOSALS
# ═══════════════════════════════════════════════════════════════════════════════
class Proposal(Base):
    """Index columns (identity + list/sort fields) plus the full builder ``record``.

    ``record`` holds the nested proposal shape: client, location, cover, description,
    terms, areas[ options[ items[ children ] ] ], pricing{discount,tax}, history.
    """
    __tablename__ = "proposals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)         # human proposal number
    title: Mapped[str] = mapped_column(String, default="New Proposal")
    customer: Mapped[str] = mapped_column(String, default="")
    owner: Mapped[str] = mapped_column(String, default="")
    status: Mapped[str] = mapped_column(String, default="draft", index=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)

    created: Mapped[str | None] = mapped_column(String, nullable=True)    # YYYY-MM-DD
    submitted: Mapped[str | None] = mapped_column(String, nullable=True)
    accepted: Mapped[str | None] = mapped_column(String, nullable=True)
    on: Mapped[str | None] = mapped_column(String, nullable=True)         # date the status happened
    mod: Mapped[str] = mapped_column(String, default="")                  # last-touched, list sort

    record: Mapped[dict] = mapped_column(JSON, default=dict)

    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)

    # Named `snapshots`, not `versions`: the response schema has a `versions` field,
    # and a relationship of the same name would be pulled in whole — every snapshot
    # with its full record — by every model_validate, only to be replaced by the
    # metadata list the router builds. The cascade is what deletes a proposal's
    # restore points with it; SQLite does not enforce the foreign key itself.
    snapshots: Mapped[list["ProposalVersion"]] = relationship(
        back_populates="proposal", cascade="all, delete-orphan",
        order_by="ProposalVersion.created_at",
    )


class ProposalVersion(Base):
    """One saved snapshot of a proposal — what Restore puts back.

    Autosave writes a row here whenever a record's CONTENT moves, so any earlier
    state of the builder can be recovered. The index fields are stored alongside the
    record because "how it looked then" includes its title and customer, not only
    its line items.

    ``digest`` hashes the record with its ``history`` removed. History is an
    append-only log — a snapshot that differed from the one before it only by its
    own log entry would keep re-snapshotting itself forever.
    """
    __tablename__ = "proposal_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey("proposals.id", ondelete="CASCADE"), index=True)

    # Display stamp in the same "YYYY-MM-DDTHH:MM" shape the history log uses, so a
    # version and a milestone can be read on one timeline. ``created_at`` is the
    # machine time, used for ordering and for the coalescing window.
    at: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, index=True)
    actor: Mapped[str] = mapped_column(String, default="")
    label: Mapped[str] = mapped_column(String, default="Saved")
    digest: Mapped[str] = mapped_column(String, default="", index=True)

    # May a later autosave fold into this row, replacing what it holds? True only
    # for a snapshot of a state produced DURING an editing burst — the states a
    # burst begins from are closed to folding, so the first edit of a session can
    # never overwrite the last thing anyone would want to go back to. See
    # ``versions.capture``.
    coalescable: Mapped[bool] = mapped_column(Boolean, default=False)

    title: Mapped[str] = mapped_column(String, default="")
    customer: Mapped[str] = mapped_column(String, default="")
    owner: Mapped[str] = mapped_column(String, default="")
    status: Mapped[str] = mapped_column(String, default="")
    value: Mapped[float | None] = mapped_column(Float, nullable=True)

    record: Mapped[dict] = mapped_column(JSON, default=dict)

    proposal: Mapped["Proposal"] = relationship(back_populates="snapshots")


# ═══════════════════════════════════════════════════════════════════════════════
# USERS, GROUPS & PERMISSIONS
# ═══════════════════════════════════════════════════════════════════════════════
class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    email: Mapped[str] = mapped_column(String, unique=True, index=True)
    role: Mapped[str] = mapped_column(String, default="Member")        # ROLES
    status: Mapped[str] = mapped_column(String, default="Active")      # Active|Invited|Suspended
    last: Mapped[str] = mapped_column(String, default="Never")
    avatar: Mapped[str] = mapped_column(String, default="")            # hue name
    # Profile fields (Settings › My Profile)
    title: Mapped[str] = mapped_column(String, default="")
    mobile: Mapped[str] = mapped_column(String, default="")
    office: Mapped[str] = mapped_column(String, default="")
    tz: Mapped[str] = mapped_column(String, default="")


class GroupPerm(Base):
    """One user group's permission set. ``perms`` is the flat {key: bool|str} map the
    prototype stores per group (GROUP_PERMS). This is the ONLY permission store —
    a person has a group, and the group has the set."""
    __tablename__ = "group_perms"

    group: Mapped[str] = mapped_column(String, primary_key=True)       # Manager|Office|...
    perms: Mapped[dict] = mapped_column(JSON, default=dict)


class Config(Base):
    """Singleton settings blobs, keyed by name: ``company_tax``, ``catalog_settings``,
    ``proposal_defaults``, ``company``. One row per settings section."""
    __tablename__ = "config"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
