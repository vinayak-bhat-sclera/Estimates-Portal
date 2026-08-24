# Estimates — Backend Server

A Python **FastAPI** backend for the Aurora **Estimates** prototype
(`../Estimates.html`). It is a faithful reimplementation of the prototype's data
model and business logic on a real, persistent server.

The prototype's own header says its backend seams are the data constants at the top
of its first `<script>` block — `PRODUCTS`, `PROPOSAL`, `USERS`, `ROLES`, `PERMS`,
`CATEGORIES`, `COMPANY_TAX`, `CATALOG_SETTINGS`, `PROPOSAL_DEFAULTS`, and the rest.
Every one of those is a table, config record or endpoint here, seeded with the exact
same values, and the pricing/tax/profit maths is a line-for-line port of the
prototype's `pricingTotals` / `profitTotals`.

---

## Quick start

```bash
cd backend
python -m venv .venv
# Windows (PowerShell):  .venv\Scripts\Activate.ps1
# macOS/Linux:           source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

Then open:

- **The app (integrated frontend):** http://127.0.0.1:8000/app/
- **Interactive API docs (Swagger):** http://127.0.0.1:8000/docs
- **ReDoc:** http://127.0.0.1:8000/redoc

Sign in with a seeded account — e.g. `preetham@riversideav.com` — and any password;
password checking is off by default (see **Authentication** below). On first run an SQLite
database (`estimates.db`) is created and seeded from the prototype constants. Delete
the file to reseed.

> Tested on Python 3.11–3.14. Requirements use version floors so pip resolves
> wheels for your interpreter.

---

## Integrated frontend (`/app`)

The Aurora prototype (`Estimates.html` + `tokens.css` + `styles.css`) is bundled
under `backend/frontend/` and served by FastAPI at **`/app/`** (same origin, so no
CORS in the browser). It is wired to the API by one added file, `integration.js`,
loaded last — the app's own 10 000 lines are untouched apart from a single
`<script>` include.

How the wiring works — two hooks, zero forks of the app logic:

- **Hydrate.** On sign-in, `integration.js` fetches every collection from the API
  (`/catalog/*`, `/clients`, `/settings/*`, `/proposals/full`) and fills the
  prototype's in-memory stores (`PRODUCTS`, `CATEGORIES`, `PROPOSALS`,
  `PROPOSAL_RECORDS`, `USERS`, `CLIENTS`/`LOCATIONS`, `SUPPLIERS`, `COMPANY_DATA`,
  `COMPANY_TAX`, `CATALOG_SETTINGS`, `PROPOSAL_DEFAULTS`, `GROUP_PERMS`) in place,
  then re-renders. These are exactly the "data seams" the prototype's header names.
- **Mirror.** `render()` is wrapped so that after any change the app makes, a
  debounced diff pushes just the changed section back to the API — proposals
  (`PUT /proposals/sync`), settings, users, clients, company catalog items and
  group permissions. One hook captures every mutation (add/edit/delete a proposal,
  edit line items, change tax, edit a group's permissions…), so changes **survive a
  reload**.
- **Revisions.** That same sync is the autosave, so it is where restore points come
  from. The app's Revert reads `e.snap` off a history entry, and `integration.js`
  supplies those from two places: it calls the app's own `seedSnapshots()` once after
  hydrate (which `buildProposalRecord` would have done, and which hydrate skips), then
  lays the real ones from `/proposals/{id}/versions?records=true` over the top when
  the History dialog opens. Versions with no matching logged event — every autosave —
  are added to the timeline as entries of their own.

  **Snapshots never travel inside the record.** `outboundRecord()` strips `snap` and
  the injected entries before every sync. They are full copies of the proposal they
  hang on, and the mirror PUTs the whole proposal set on each debounced save: with
  them in, this data goes from 107 KB to 448 KB per push and grows with every revert.
  Measured after the change: 448 KB held in memory, **112 KB on the wire**.

  Two things that will break if changed carelessly: redraws of an open dialog must
  use `refreshModal()` (this build hands `openModal` a one-shot string, so `render()`
  leaves the dialog untouched), and the server-side restore path must re-baseline the
  mirror before anything can push, or the next sync sends the pre-restore state
  straight back over the top of the restore.

Fail-safe: if the backend is unreachable, hydrate fails and mirroring stays off, so
the app runs on its in-memory seed exactly as the standalone prototype did and never
overwrites the backend with seed data.

Verified end-to-end in a browser: create → edit line item → reload (persists) →
delete (reconciles), plus settings changes; `#328` (the worked example) totals
**\$64,452.96** identically on both sides.

> The bundle is a copy — your original files in `…/av-catalog-design-system/prototype`
> are untouched. To re-bundle after editing them, copy the three files into
> `backend/frontend/` (renaming `Estimates.html` → `index.html`) and keep the
> `integration.js` include line.

## Architecture

```
backend/
  run.py                 # dev launcher (uvicorn, autoreload)
  requirements.txt
  frontend/              # the integrated app, served at /app
    index.html           #   the Aurora prototype (was Estimates.html) + integration <script>
    tokens.css           #   Aurora design tokens (verbatim)
    styles.css           #   application CSS (verbatim)
    integration.js       #   hydrate + mirror layer (the only added file)
  app/
    main.py              # FastAPI app, CORS, router wiring, startup seed
    config.py            # settings (env-overridable, ESTIMATES_ prefix)
    database.py          # SQLAlchemy engine / session / Base
    models.py            # ORM tables
    schemas.py           # Pydantic request/response models
    constants.py         # fixed vocabularies transcribed from the prototype
    seed_data.py         # seed ROWS (products, clients, users, proposals…)
    seed.py              # populates an empty DB
    records.py           # builder-shape factories + permission derivation
    pricing.py           # totals / tax / profit engine (port of pricingTotals)
    versions.py          # proposal snapshots: capture, coalesce, prune, restore
    services.py          # product resolution, pricing bridge, serialisers
    aviq.py              # AV-iQ live catalog client (server-side proxy)
    routers/
      meta.py            # reference lists + cover images
      auth.py            # session / "signed in as"
      catalog.py         # company catalog, products, suppliers, brands
      aviq_proxy.py      # live AV-iQ proxy endpoints
      clients.py         # clients & locations
      proposals.py       # index + builder (areas, items, pricing, status, history)
      users.py           # Settings › Users, User Groups, permissions
      settings.py        # Settings › Tax, Catalog, Proposals, Company, Profile
```

**Why proposals store a JSON `record`.** The prototype's builder edits one deeply
nested object per proposal (`PROPOSAL_RECORDS`): areas → options → line items →
attached children, plus pricing buckets, tax, description, terms and history. That
object *is* the proposal, so the `proposals` table keeps the list/sort columns
relationally (id, title, customer, owner, status, dates, value) **and** the whole
builder record as a JSON column.

Every endpoint that edits the record recomputes the index `value` from it with the
pricing engine, so the two can never disagree. The one deliberate exception is
`PUT /proposals/sync`, which stores the value the frontend reports: in the prototype
the index `value` is independent seed data, and many drafts carry a headline figure
while their line items are still unpriced. The live computed total is always
available separately from `GET /proposals/{id}` → `totals`.

---

## The three sections, mapped to the API

### 1 · Catalog

Company catalog (**Custom Parts**, **Labor**, **Fees** — the `co-*` categories)
sits ahead of the AV-iQ tree, exactly as in the UI. Each product carries computed
pricing (`msrp` / `cost` / `sell` / `profitPct`) derived the way `pricing(p)` does:
`cost = msrp × 0.715`, and `sell` is either MSRP (house default) or a markup from
cost when Settings › Catalog is set to `markup`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/catalog/categories` | Category roots (company first, then AV-iQ) |
| GET | `/catalog/products` | Products, filter by `cat`, `q`, `band`, `stock`, `company` |
| GET | `/catalog/products/{id}` | One product with computed pricing |
| POST | `/catalog/products` | Create a company item (Custom Part / Labor / Fee) |
| PATCH | `/catalog/products/{id}` | Edit an item |
| DELETE | `/catalog/products/{id}` | Remove an item |
| GET | `/catalog/suppliers` | Supplier directory (price tiers / API accounts) |
| GET | `/catalog/brands` | Distinct manufacturers with counts |
| GET | `/catalog/price-bands`, `/catalog/stock-status` | Reference |

**Live AV-iQ proxy** (optional; solves the prototype's mixed-content problem and
keeps credentials server-side).

> **No AV-iQ credential is in this repository.** Every key defaults to empty in
> `config.py` and is read from the environment or `backend/.env`, which is
> gitignored. Unset, `aviq_ready()` is False, `/aviq/*` answers **503**, and the app
> runs on the seeded catalog. `GET /aviq/status` names exactly which settings are
> still missing (names only — never values).
>
> The current target is the **sandbox**, `https://sandbox.api.portal.io`. The
> published API documentation (v5.7) lists each endpoint's inputs and outputs but
> says nothing about the host's path prefix or how an application key and secret are
> transmitted, so both are configuration rather than code:
> `ESTIMATES_AVIQ_AUTH` selects `header` | `query` | `basic` | `none`, and
> `ESTIMATES_AVIQ_KEY_PARAM` / `_SECRET_PARAM` name the key and secret on the wire.
> Confirming the real scheme is an edit to `.env`, not to `aviq.py`. See
> `.env.example`.

| Method | Path | AV-iQ call |
|---|---|---|
| GET | `/aviq/status` | is the proxy configured, and if not what is missing |
| GET | `/aviq/categories?tier=tier1&idList=` | `getcategoriesjson` |
| GET | `/aviq/brands?categoryId=` | `getmanufacturersjson` |
| GET | `/aviq/products?option=&id=&keyword=&page=&pageSize=` | `getproductsjson` |
| GET | `/aviq/products/{aviqId}` | product detail (core + images + specs + features + relations) |
| GET | `/aviq/image?src=` | one product image, fetched server-side (see below) |

**Why images are proxied.** `cdn-images.av-iq.com` presents its **leaf certificate
twice** instead of leaf + intermediate, so nothing can build a path from it to a
trusted root on its own. The certificate is otherwise fine — DigiCert-issued, in
date, correct SAN — but browsers that have not already cached the intermediate
reject every product image with `ERR_CERT_AUTHORITY_INVALID`. `/aviq/image` moves
the handshake server-side, where `aviq.ssl_context()` supplies the missing
intermediate from `app/certs/` so verification **succeeds** — nothing is disabled,
and an actually-untrusted certificate is still rejected. `src` is checked against
`aviq_image_hosts` before any fetch, so the endpoint cannot be used to make the
server request arbitrary URLs. Needs no credentials, so it works even when the API
side is unconfigured. Set `ESTIMATES_AVIQ_PROXY_IMAGES=false` once AV-iQ fixes their
chain.

### 2 · Proposals

The index (list with the prototype's filters and sorts) and the builder.

| Method | Path | Purpose |
|---|---|---|
| GET | `/proposals` | Index. Filters: `tab` (all/progress/won), `status`, `owner`, `q`, `mine`, `hideClosed`, `dateType`+`from`/`to`; `sort` = mine/modified/value/number |
| POST | `/proposals` | Create a proposal (optionally attach a `client`) |
| GET | `/proposals/{id}` | Full record + `totals` + `profit` |
| PATCH | `/proposals/{id}` | Patch record and/or identity fields; recomputes value |
| DELETE | `/proposals/{id}` | Delete |
| POST | `/proposals/{id}/clone` | Clone (history starts with a `Cloned` entry) |
| POST | `/proposals/{id}/status` | Transition status; writes a history milestone |
| GET | `/proposals/{id}/history` | The event log |
| GET | `/proposals/{id}/totals` | Totals + profit only |
| POST | `/proposals/{id}/areas` · DELETE `/…/areas/{aid}` | Add / remove an area |
| POST | `/proposals/{id}/areas/{aid}/items` | Add a line item (any catalog product) |
| PATCH | `/proposals/{id}/items/{iid}` · DELETE `/…/items/{iid}` | Edit / remove a line |
| PUT | `/proposals/{id}/pricing` | Replace the pricing block (per-bucket discount + tax) |
| GET | `/proposals/{id}/versions` | Restore points, newest first, with what each is worth |
| GET | `/proposals/{id}/versions/{vid}` | One snapshot in full (the record as it stood) |
| POST | `/proposals/{id}/versions` | Snapshot the proposal now, under a `label` you choose |
| POST | `/proposals/{id}/versions/{vid}/restore` | Put the proposal back to that snapshot |

**Version history (Revert).** The frontend build ships the Revert UI — a confirm
dialog, a `Reverted` milestone, and an `applySnapshot` that swaps a whole record in.
What it cannot do on its own is *hold* the revisions: it fills them in
`buildProposalRecord()`, which hydrate bypasses, so against this backend every Revert
button would answer "Nothing to revert to". The backend is the store behind that UI —
every autosave that moves a proposal's **content** is kept as a snapshot in
`proposal_versions`, and `integration.js` hands them to the UI unchanged.

- **What is a version.** The record with its `history` removed — history is the log
  of what happened *to* the proposal, not part of what it *is*. Snapshots also store
  the index fields (title, customer, owner, status, value) as they stood.
- **When one is written.** On `PUT /proposals/sync` (the autosave), for each proposal
  whose content actually differs from its newest snapshot — sync sends the whole set
  every time, so without that test one edit would version all twenty. Also on create,
  clone, every status transition, every builder endpoint, and on demand.
- **Snapshots are keyed to the STAGE.** Every autosave while a proposal sits in Draft
  folds into the Draft snapshot; a status change captures with `force`, which opens a
  new one. So the history reads as the list of places a proposal has been rather than
  a list of keystrokes, and reverting to "Submitted" lands on everything that was true
  when it was submitted. Folding can only discard a state produced *within* a stage —
  the state a stage began in is closed to it, so at most two snapshots exist per
  stage: how it began, and how it ended.
- **Retention.** `ESTIMATES_VERSION_KEEP` (default 50) per proposal, oldest dropped
  first; 0 for unlimited. A proposal's snapshots are deleted with it.
- **Startup backfill.** Any proposal with no snapshot gets one of where it stands, so
  the first edit made against it has somewhere to go back to.
- **Reverting** snapshots the state being left first (so it can be undone), keeps the
  live history log and writes a `Reverted` milestone onto it, and leaves **status and
  its dates alone** — for the prototype's own reason that rolling an accepted proposal
  back to earlier prices "would quietly reopen a closed agreement". Restoring to the
  state already on screen is a no-op, not an error.

**Pricing rules (ported exactly):** three buckets — parts / labor / fees — chosen
by a product's catalog category (`co-labor`→labor, `co-fees`→fees, else parts). A
line is `qty × sell`; attachments are one level deep and each counts on its own.
Only an area's **selected option** is quoted. Per-bucket discount is `pct` or
`fixed`, clamped to `[0, gross]`; **labor is never bucket-discounted**. Tax applies
to each taxed bucket's **net** (post-discount). Profit revenue is net (tax
excluded), cost is `unitCost × qty` with `unitCost = cost or msrp × 0.715`.

### 3 · Settings

The prototype's one scrolling Settings page — My Profile, Users, User Groups, Sales
Tax, Catalog, Proposals.

| Method | Path | Section |
|---|---|---|
| GET/PUT | `/settings/tax` | Sales Tax (`basis` client/company/manual, `rate`, `on.{parts,labor,fees}`, `states`) |
| GET/PUT | `/settings/catalog` | Catalog (`industries`, `brands`, `sellBasis` msrp/markup, `markup`) |
| GET/PUT | `/settings/proposals` | Proposal defaults (`expiry`, warnings, `pdfSize`, `noPageBreaks`) |
| GET/PUT | `/settings/company` | Company name / address / logo |
| GET/PUT | `/settings/profile` | My Profile (current user) |
| GET | `/settings/users` | Directory (role, group, owned-proposal count) |
| POST | `/settings/users` | Invite |
| PATCH | `/settings/users/{id}` | Edit |
| POST | `/settings/users/{id}/group?group=` | Change User Group |
| DELETE | `/settings/users/{id}` | Remove |
| GET | `/settings/groups` | The five groups with permission counts + members |
| GET | `/settings/groups/{group}` | One group's permission set |
| PUT | `/settings/groups/{group}/perms` | Set permissions (child/lock invariants enforced) |
| POST | `/settings/groups/{group}/restore` | Restore shipped defaults |
| GET | `/settings/permissions/matrix` | Legacy role×permission matrix (`#/permissions`) |

**Permission model:** permissions live per **group**, not per person — a user has a
group and the group has the set (the prototype's single source of truth). Two
invariants are enforced on every write: locked rows stay on, and a child permission
cannot be on while its parent is off (`normalise_perms`).

### Cross-cutting

| Method | Path | Purpose |
|---|---|---|
| GET | `/meta` | Every reference list in one call (roles, statuses, expiry options, area presets, tax bases, PDF sizes, states, permission rows…) |
| GET | `/meta/cover-images?client=` | Cover-image library (dealer + licensed stock) |
| GET | `/meta/defaults` | House description + standard terms a new proposal starts from |
| GET/POST | `/clients`, `/clients/{id}` | Clients (person or company) |
| GET/POST | `/clients/{id}/locations` | A client's sites |
| POST | `/auth/login`, `/auth/logout`, GET `/auth/session` | Session |

---

## Authentication

**Currently OFF.** `ESTIMATES_AUTH_REQUIRED` defaults to `false`, and with it off the
backend behaves the way the prototype always did: any password opens a known account,
an unknown address joins the directory, endpoints answer without a token, and a
group's permissions are shown but never enforced.

The machinery is built and tested either way — the flag only decides whether it says
no. Set `ESTIMATES_AUTH_REQUIRED=true` and all of the following becomes real.

A token is issued and used in **both** modes, because that is what lets the history
log record who made a change rather than guessing.

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/login` | email + password → `{token, user, group, perms}` |
| POST | `/auth/logout` | revoke this token |
| GET | `/auth/session` | who this token belongs to, and what their group allows |
| POST | `/auth/password` | change your own; revokes every other session |

- Passwords are scrypt-hashed (stdlib, self-describing — see `app/security.py`); an
  account with an empty hash cannot be signed into at all. **Only checked when
  `ESTIMATES_AUTH_REQUIRED=true`.**
- Tokens are 32 random bytes, stored only as their SHA-256.
  `ESTIMATES_SESSION_TTL_HOURS` (default 12).
- **Reads are gated as well as writes** (when the flag is on). The exceptions are
  `/auth/*`, `/health` and `/aviq/image` — the last because a browser sends no
  `Authorization` header for an `<img src>`, and that endpoint carries no data of
  ours. With the flag off, a caller with no token falls back to the `X-User-Email`
  header and then to the default account, so curl and Swagger keep working.
- Permissions come from the caller's **group**: `editProposals` gates proposal
  writes, `editItems` the catalog, `propVis` narrows the proposal list to the
  caller's own, and Settings/Users are Manager-only. Enforced only when the flag
  is on; displayed either way.
- Attribution comes from the token: a status change is logged against whoever pressed
  it, not the proposal's owner, and a proposal is owned by whoever created it.
- Once a proposal is `accepted` or `completed` its salesperson is fixed — 409 on any
  attempt to move it, through either `PATCH` or `sync`. **This one is enforced in
  both modes**: it is a business rule about the record, not an access control.

> **Development password.** `ESTIMATES_SEED_PASSWORDS=true` (default) gives seeded
> accounts the password `estimates` so the demo data can be signed into. It only
> fills in accounts that have none. Turn it off for anything resembling production.

## Configuration

All settings are environment-overridable with the `ESTIMATES_` prefix (see
`.env.example`) — database URL, seeding, CORS origins, and the AV-iQ proxy
credentials/toggle.
