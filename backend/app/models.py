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

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base, JSONType


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# Every timestamp column. `timezone=True` maps to TIMESTAMPTZ on PostgreSQL, which
# stores an absolute instant and hands it back aware. SQLite has no such type and
# returns naive datetimes for the same values, which is why this codebase grew an
# `_as_utc()` helper in three separate modules to stop `aware - naive` raising at
# runtime. On Postgres that whole class of bug does not arise.
TS = DateTime(timezone=True)


# ═══════════════════════════════════════════════════════════════════════════════
# CATALOG
# ═══════════════════════════════════════════════════════════════════════════════
class Category(Base):
    """Every catalog category, of both kinds, in one table.

    ``is_company`` is the discriminator:

    * **True** — the company's own catalog, and the only catalog this system stores.
      A TREE: Custom Parts, Labor and Fees are fixed roots and ``parent_id`` hangs any
      depth beneath them, so "Labor" can hold "Programming" and that can hold more.
    * **False** — AV-iQ's top tier, kept purely as the offline fallback the catalog
      falls back to when the live API cannot be reached. Nothing here is authoritative;
      AV-iQ is fetched live on every request and never persisted.

    ``kind`` is the pricing bucket — parts / labor / fees — denormalised onto every
    node from its branch root, so the pricing engine never walks the tree mid-total.
    It is inherited on create and cannot be set on a child: labour is the bucket a
    discount may not touch, and a sub-category free to name its own bucket would be a
    way to make labour discountable by filing it one level down.
    """
    __tablename__ = "categories"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    icon: Mapped[str] = mapped_column(String, default="")
    count: Mapped[int] = mapped_column(Integer, default=0)
    is_company: Mapped[bool] = mapped_column(Boolean, default=False)
    sort: Mapped[int] = mapped_column(Integer, default=0)

    # ── The company tree ────────────────────────────────────────────────────────
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("categories.id", ondelete="CASCADE"), nullable=True, index=True)
    # parts | labor | fees — the pricing bucket for this whole branch.
    kind: Mapped[str] = mapped_column(String, default="parts", index=True)

    # ``portal`` marks a row brought over by the one-time import, so a re-run updates
    # it instead of duplicating it. Anything made here afterwards is ``local``.
    source: Mapped[str] = mapped_column(String, default="local")
    source_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)

    children: Mapped[list["Category"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan", order_by="Category.sort")
    parent: Mapped["Category | None"] = relationship(
        back_populates="children", remote_side="Category.id")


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
    specs: Mapped[dict | None] = mapped_column(JSONType, nullable=True)

    # Where this row came from. ``portal`` marks a row brought over by the importer,
    # keyed by the portal's own id so a re-run UPDATES it instead of inserting a
    # second copy — the difference between an import you can repeat and one you can
    # only ever do once. Everything made here afterwards is ``local``.
    source: Mapped[str] = mapped_column(String, default="local", index=True)
    source_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)

    # ── Facts about the item that change what it costs the customer ─────────────
    # Both were carried in `specs` by the Portal import and could not be edited or
    # queried. They are pricing facts, so they are columns.
    #
    # A recurring service is billed per period rather than once. Tax exempt means the
    # line is not taxed whatever the proposal's tax settings say — a per-item
    # override of a per-proposal rule, which is why it cannot live in the tax block.
    recurring_service: Mapped[bool] = mapped_column(Boolean, default=False)
    tax_exempt: Mapped[bool] = mapped_column(Boolean, default=False)

    # ── How sell and cost are arrived at ────────────────────────────────────────
    # NULL mode means "follow Settings › Catalog", which is what every item did
    # before these existed. Set, they override it for this item alone:
    #
    #   sell   fixed   -> sell_value is the price, in currency
    #          percent -> sell_value is a margin, applied over cost
    #   cost   fixed   -> cost_value is the cost, in currency
    #          percent -> cost_value is a percentage of MSRP
    #
    # Stored as mode + value rather than as a computed number, because a rate card
    # that says "always 40% over cost" has to keep saying that after the cost moves.
    sell_mode: Mapped[str | None] = mapped_column(String, nullable=True)
    sell_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_mode: Mapped[str | None] = mapped_column(String, nullable=True)
    cost_value: Mapped[float | None] = mapped_column(Float, nullable=True)

    # An uploaded picture, or an absolute URL. Company items have no AV-iQ image to
    # fall back on, so without this every custom part shows the same empty box.
    image_url: Mapped[str] = mapped_column(String, default="")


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

    # ── The names as QUOTED ─────────────────────────────────────────────────────
    # Kept as text on purpose, for the same reason a line item keeps a catalog
    # snapshot: a proposal is a record of what the customer was sent. Rename a
    # salesperson or a client afterwards and last quarter's accepted quote should
    # still say who sent it and to whom.
    customer: Mapped[str] = mapped_column(String, default="")
    owner: Mapped[str] = mapped_column(String, default="")

    # ── The links, for JOINing ──────────────────────────────────────────────────
    # A name is not a key. Before these existed, "proposals by salesperson" was a
    # string match that broke the moment somebody married, and the client link lived
    # only inside the JSON record where no report could reach it. Nullable because a
    # proposal can legitimately precede its client being chosen, and ON DELETE SET
    # NULL because deleting a user must never delete their proposals.
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[str | None] = mapped_column(
        ForeignKey("clients.id", ondelete="SET NULL"), nullable=True, index=True)

    status: Mapped[str] = mapped_column(String, default="draft", index=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)

    created: Mapped[str | None] = mapped_column(String, nullable=True)    # YYYY-MM-DD
    submitted: Mapped[str | None] = mapped_column(String, nullable=True)
    accepted: Mapped[str | None] = mapped_column(String, nullable=True)
    on: Mapped[str | None] = mapped_column(String, nullable=True)         # date the status happened
    mod: Mapped[str] = mapped_column(String, default="")                  # last-touched, list sort

    record: Mapped[dict] = mapped_column(JSONType, default=dict)

    updated_at: Mapped[datetime] = mapped_column(TS, default=_utcnow, onupdate=_utcnow)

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
    created_at: Mapped[datetime] = mapped_column(TS, default=_utcnow, index=True)
    actor: Mapped[str] = mapped_column(String, default="")
    label: Mapped[str] = mapped_column(String, default="Saved")
    digest: Mapped[str] = mapped_column(String, default="", index=True)

    # The proposal's status when this was taken. Snapshots are keyed to the STAGE
    # they belong to: everything done while a proposal sits in Draft folds into one
    # Draft snapshot, and moving to Submitted opens a new one. That is what makes the
    # history a list of stages rather than a list of keystrokes.
    stage: Mapped[str] = mapped_column(String, default="", index=True)

    # May a later autosave fold into this row, replacing what it holds? False for
    # anything captured deliberately — a status change, a revert — so the moment a
    # stage BEGAN is never overwritten by the edits that followed it.
    coalescable: Mapped[bool] = mapped_column(Boolean, default=False)

    title: Mapped[str] = mapped_column(String, default="")
    customer: Mapped[str] = mapped_column(String, default="")
    owner: Mapped[str] = mapped_column(String, default="")
    status: Mapped[str] = mapped_column(String, default="")
    value: Mapped[float | None] = mapped_column(Float, nullable=True)

    record: Mapped[dict] = mapped_column(JSONType, default=dict)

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

    # scrypt, self-describing — see app/security.py. Empty means the account cannot
    # be signed into at all, which is the correct state for an invited user who has
    # not set one yet, and for every seeded row when password seeding is off.
    password_hash: Mapped[str] = mapped_column(String, default="")
    password_set_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)

    sessions: Mapped[list["Session"]] = relationship(
        back_populates="user", cascade="all, delete-orphan")


class Session(Base):
    """One signed-in browser.

    Only the SHA-256 of the token is kept: the token itself lives in the client and
    nowhere else, so a copy of this table does not let anyone act as its users.
    Rows are deleted on sign-out and swept once expired — an expired row left behind
    is a session someone believes is gone.
    """
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String, unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    created_at: Mapped[datetime] = mapped_column(TS, default=_utcnow)
    expires_at: Mapped[datetime] = mapped_column(TS, index=True)
    last_seen: Mapped[datetime] = mapped_column(TS, default=_utcnow)

    user: Mapped["User"] = relationship(back_populates="sessions")


class GroupPerm(Base):
    """One user group's permission set. ``perms`` is the flat {key: bool|str} map the
    prototype stores per group (GROUP_PERMS). This is the ONLY permission store —
    a person has a group, and the group has the set."""
    __tablename__ = "group_perms"

    group: Mapped[str] = mapped_column(String, primary_key=True)       # Manager|Office|...
    perms: Mapped[dict] = mapped_column(JSONType, default=dict)


class Config(Base):
    """Singleton settings blobs, keyed by name: ``company_tax``, ``catalog_settings``,
    ``proposal_defaults``, ``company``. One row per settings section."""
    __tablename__ = "config"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JSONType, default=dict)
