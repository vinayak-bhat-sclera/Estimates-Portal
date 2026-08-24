"""Pydantic request/response models.

The deeply-nested proposal builder record (areas -> options -> items -> children,
pricing, history) is passed through as free-form dicts — it is the prototype's own
object shape and the pricing engine validates its numeric fields. Flat entities are
strongly typed.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ── Catalog ─────────────────────────────────────────────────────────────────────
class CategoryOut(ORMModel):
    id: str
    name: str
    icon: str = ""
    count: int = 0
    is_company: bool = False


class ProductBase(BaseModel):
    cat: str
    mfr: str = ""
    name: str = ""
    sku: str = ""
    price: float | None = None
    msrp: float | None = None
    cost: float | None = None
    stock: str = "in"
    qty: int = 0
    icon: str = ""
    lead: str = ""
    blurb: str = ""


class ProductCreate(ProductBase):
    id: str | None = None


class ProductUpdate(BaseModel):
    """Every editable column. ``icon`` and ``lead`` were missing, which meant the two
    fields the catalog card actually shows could be set on create and never changed."""
    cat: str | None = None
    mfr: str | None = None
    name: str | None = None
    sku: str | None = None
    price: float | None = None
    msrp: float | None = None
    cost: float | None = None
    stock: str | None = None
    qty: int | None = None
    icon: str | None = None
    lead: str | None = None
    blurb: str | None = None


class ProductOut(ORMModel):
    id: str
    cat: str
    mfr: str = ""
    name: str = ""
    sku: str = ""
    price: float | None = None
    msrp: float | None = None
    cost: float | None = None
    stock: str = "in"
    qty: int = 0
    icon: str = ""
    lead: str = ""
    blurb: str = ""
    is_company: bool = False
    # Computed pricing (msrp/cost/sell/profitPct) attached by the router.
    pricing: dict[str, Any] | None = None


class SupplierOut(ORMModel):
    id: int
    name: str
    api: str | None = None
    level: str | None = None
    updated: str | None = None
    pending: bool = False


# ── Clients & locations ─────────────────────────────────────────────────────────
class LocationBase(BaseModel):
    street: str = ""
    suite: str = ""
    city: str = ""
    state: str = ""
    country: str = "United States"
    postal: str = ""
    def_location: bool = False
    def_billing: bool = False


class LocationCreate(LocationBase):
    client: str


class LocationOut(ORMModel):
    id: str
    client: str
    street: str = ""
    suite: str = ""
    city: str = ""
    state: str = ""
    country: str = "United States"
    postal: str = ""
    def_location: bool = False
    def_billing: bool = False
    oneLine: str | None = None


class ClientBase(BaseModel):
    """A client: the named person a proposal is addressed to.

    There is no longer a second "company" kind. A client is always a person — the
    contact the proposal is sent to — and ``company`` is the organisation they buy on
    behalf of, carried on every record as an optional line. That is the frontend's
    model, and having two shapes on one side and one on the other is how a
    "company" client ends up rendering as a blank name.

    Required: a first name, an email and a phone. The name is what the proposal is
    addressed to; the other two are how it gets there, and a proposal is something
    you send. ``kind`` is retained at ``person`` so existing stored records and API
    clients keep the shape they already have.
    """
    kind: Literal["person", "company"] = "person"
    first: str = ""
    last: str = ""
    company: str = ""
    email: str = ""
    phone: str = ""
    cc_proposals: str = ""
    cc_invoices: str = ""

    @model_validator(mode="after")
    def _required_fields(self):
        missing: list[str] = []
        if not (self.first or "").strip():
            missing.append("a first name")
        if not (self.email or "").strip():
            missing.append("an email address")
        if not (self.phone or "").strip():
            missing.append("a phone number")
        if missing:
            raise ValueError("A client needs " + ", ".join(missing) + ".")
        return self


class ClientCreate(ClientBase):
    pass


class ClientOut(ORMModel):
    id: str
    kind: str
    first: str = ""
    last: str = ""
    company: str = ""
    email: str = ""
    phone: str = ""
    cc_proposals: str = ""
    cc_invoices: str = ""
    name: str | None = None
    locations: list[LocationOut] = []


class CoverImageOut(ORMModel):
    id: str
    label: str
    hue: int
    mark: str | None = None
    client: str | None = None
    stock: bool = False
    src: str | None = None


# ── Custom (company) catalog ────────────────────────────────────────────────────
class CustomCategoryOut(ORMModel):
    id: str
    parent_id: str | None = None
    name: str
    # parts | labor | fees — the pricing bucket for the whole branch.
    kind: str = "parts"
    icon: str = ""
    sort: int = 0
    source: str = "local"
    source_id: str | None = None
    # Items filed directly here, and everything the branch holds beneath it.
    count: int = 0
    total_count: int = 0
    children: list["CustomCategoryOut"] = []


class CustomCategoryCreate(BaseModel):
    name: str
    parent_id: str | None = None
    icon: str | None = None
    sort: int | None = None
    # Only read for a new ROOT. A child inherits its parent's bucket, and letting it
    # declare one would be a way to make labour discountable by filing it a level down.
    kind: str | None = None


class CustomCategoryUpdate(BaseModel):
    name: str | None = None
    icon: str | None = None
    sort: int | None = None
    parent_id: str | None = None


# ── Proposals ───────────────────────────────────────────────────────────────────
class ProposalRow(ORMModel):
    id: int
    title: str
    customer: str
    owner: str
    status: str
    value: float | None = None
    created: str | None = None
    submitted: str | None = None
    accepted: str | None = None
    on: str | None = None
    mod: str = ""
    # Live-computed total from the record's line items.
    computed: float | None = None


class ProposalVersionMeta(ORMModel):
    """One restorable snapshot, without the record — enough to list it on the
    timeline and to say what restoring it would be worth."""
    id: int
    proposal_id: int
    at: str                          # "YYYY-MM-DDTHH:MM", as the history log stamps
    created_at: datetime
    actor: str = ""
    label: str = "Saved"
    # The proposal's status when this was taken. Snapshots are one per stage, so this
    # is what pairs a snapshot with the log entry that opened its stage.
    stage: str = ""
    title: str = ""
    customer: str = ""
    status: str = ""
    value: float | None = None
    # Computed from the snapshot itself, so the list can show what it was worth.
    total: float | None = None
    areas: int = 0
    items: int = 0
    # True for the snapshot that matches the proposal as it stands right now.
    current: bool = False


class ProposalVersionDetail(ProposalVersionMeta):
    record: dict[str, Any]


class ProposalDetail(ProposalRow):
    record: dict[str, Any]
    totals: dict[str, Any] | None = None
    profit: dict[str, Any] | None = None
    # Snapshot metadata, newest first. Sent with /full so one boot call hydrates the
    # timeline's restore points along with everything else.
    versions: list[ProposalVersionMeta] | None = None


class ProposalCreate(BaseModel):
    title: str = "New Proposal"
    customer: str = ""
    owner: str | None = None
    client: str | None = None       # a client id to attach immediately


class ProposalRecordUpdate(BaseModel):
    """Patch the builder record and/or index fields."""
    title: str | None = None
    customer: str | None = None
    owner: str | None = None
    record: dict[str, Any] | None = None


class StatusChange(BaseModel):
    status: str
    detail: str | None = None


# ── Users, groups, settings ─────────────────────────────────────────────────────
class UserBase(BaseModel):
    name: str
    email: EmailStr
    role: str = "Member"
    status: str = "Active"


class UserCreate(UserBase):
    pass


class UserUpdate(BaseModel):
    name: str | None = None
    email: EmailStr | None = None
    role: str | None = None
    status: str | None = None
    title: str | None = None
    mobile: str | None = None
    office: str | None = None
    tz: str | None = None


class UserOut(ORMModel):
    id: int
    name: str
    email: str
    role: str
    status: str
    last: str = "Never"
    avatar: str = ""
    title: str = ""
    mobile: str = ""
    office: str = ""
    tz: str = ""
    group: str | None = None
    props: int | None = None


class GroupPermUpdate(BaseModel):
    perms: dict[str, Any]


class GroupPermOut(BaseModel):
    group: str
    desc: str = ""
    perms: dict[str, Any]
    counts: dict[str, int]
    customized: bool = False
    members: int = 0


class ConfigUpdate(BaseModel):
    value: dict[str, Any]


class ProfileUpdate(BaseModel):
    first: str | None = None
    last: str | None = None
    email: EmailStr | None = None
    title: str | None = None
    mobile: str | None = None
    office: str | None = None
    tz: str | None = None


# ── Auth ────────────────────────────────────────────────────────────────────────
class LoginRequest(BaseModel):
    email: EmailStr
    password: str
    # Only read when auth_required is off AND the address is new, where the prototype
    # created an account rather than refusing. Ignored otherwise.
    name: str | None = None


class LoginOut(BaseModel):
    """The only response that ever carries a token — sign-in. ``/auth/session``
    reuses the shape with an empty one, because the client already holds the only
    copy and re-sending it would put it in another log."""
    token: str = ""
    expires_at: datetime | None = None
    user: UserOut | None = None
    # What the caller's GROUP allows, sent with the identity so the UI can hide what
    # the API would refuse anyway. The API refuses it regardless — this is for the
    # interface, never the enforcement.
    perms: dict[str, Any] = {}
    group: str = ""


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class SessionOut(BaseModel):
    user: UserOut | None = None
    authenticated: bool = False
