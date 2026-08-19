# Estimates — Project Handoff & Onboarding

> **Purpose of this file:** hand this project to a fresh Claude (or developer) with
> zero prior context so they can understand it and resume development immediately.
> Read it top to bottom once; every path, command, rule, and open decision you need
> is here.

---

## 1. What this project is

**Estimates** is an AV-integration quoting tool (catalog → proposals → settings),
originally delivered as a **single-file HTML prototype** (the "Aurora Design
System" prototype). Two things were built on top of it:

1. **A Python backend** (FastAPI + SQLAlchemy + SQLite) that faithfully mirrors the
   prototype's data model and business logic — every data "seam" the prototype
   named as a constant is a table/endpoint, and the pricing/tax/profit maths is a
   line-for-line port of the prototype's JS.
2. **A frontend↔backend integration** so the actual Aurora UI runs against the
   backend, with all changes persisting across reloads.

Everything now lives self-contained under **`backend/`** and is served as one app.

**Domain:** a dealer ("Access Online" / "Riverside AV") quotes AV equipment.
- **Catalog** = a company catalog (Custom Parts / Labor / Fees, ids prefixed `co-`)
  shown ahead of a huge external **AV-iQ** manufacturer catalog.
- **Proposals** = an index (list with filters) + a builder (areas → options → line
  items → attachments, per-bucket discounts, tax, description, terms, history).
- **Settings** = My Profile, Users, User Groups (+permissions), Sales Tax, Catalog
  defaults, Proposal defaults.

---

## 2. Where everything lives (absolute paths)

```
C:\Users\VinayakaBhat\Downloads\Estimates\Estimates\prototype\      ← git root, cwd
├─ ONBOARDING.md                        ← this file
├─ Estimates.html                       ← ORIGINAL prototype #1 (inline CSS). Reference only.
├─ backend\                             ← THE PROJECT (everything needed to run)
│  ├─ run.py                            ← dev launcher: python run.py → :8000, autoreload
│  ├─ requirements.txt                  ← version FLOORS (works on Python 3.11–3.14)
│  ├─ README.md                         ← full architecture + endpoint reference
│  ├─ estimates.db                      ← SQLite (auto-created + seeded on first run)
│  ├─ .venv\                            ← virtualenv (already created, deps installed)
│  ├─ frontend\                         ← the integrated app, served at /app
│  │  ├─ index.html                     ← the Aurora prototype (COPY of Estimates.html) + 1 <script>
│  │  ├─ tokens.css                     ← Aurora design tokens (verbatim copy)
│  │  ├─ styles.css                     ← application CSS (verbatim copy)
│  │  └─ integration.js                 ← THE integration layer (hydrate + mirror). Only added file.
│  └─ app\                              ← FastAPI application
│     ├─ main.py                        ← app wiring, CORS, startup seed, /app static mount
│     ├─ config.py                      ← settings (env override prefix ESTIMATES_)
│     ├─ database.py                    ← SQLAlchemy engine/session/Base
│     ├─ models.py                      ← ORM tables (SOURCE OF TRUTH for schema)
│     ├─ schemas.py                     ← Pydantic request/response models
│     ├─ constants.py                   ← fixed vocabularies transcribed from the prototype
│     ├─ seed_data.py                   ← seed ROWS (products, clients, users, proposals…)
│     ├─ seed.py                        ← populates an empty DB
│     ├─ records.py                     ← builder-shape factories + permission derivation
│     ├─ pricing.py                     ← totals/tax/profit engine (port of pricingTotals)
│     ├─ services.py                    ← product resolution, pricing bridge, serialisers
│     ├─ aviq.py                        ← AV-iQ live catalog client (server-side proxy)
│     └─ routers\                       ← one module per UI section
│        ├─ meta.py        (reference lists + cover images)
│        ├─ auth.py        (session / "signed in as")
│        ├─ catalog.py     (company catalog, products, suppliers, brands + company-products/sync)
│        ├─ aviq_proxy.py  (live AV-iQ proxy)
│        ├─ clients.py     (clients & locations + /sync)
│        ├─ proposals.py   (index + builder + /full + /sync)
│        ├─ users.py       (Users, User Groups, permissions + /users/sync)
│        └─ settings.py    (Tax, Catalog, Proposals defaults, Company, Profile)
└─ (siblings _app.src.html, Estimates_main.html etc. are older artifacts — ignore)

C:\Users\VinayakaBhat\Downloads\Estimates-css\av-catalog-design-system\prototype\   ← the DESIGN SOURCE
   Estimates.html, tokens.css, styles.css   ← the frontend the user provided; backend\frontend is a COPY of these
```

**Not needed to run:** either original `Estimates.html`. The running app uses only
`backend\frontend\index.html`. Keep the `av-catalog-design-system` copy as the
editable design source (re-copy into `backend\frontend\` after UI edits).

---

## 3. How to run it (Windows / PowerShell)

```
cd C:\Users\VinayakaBhat\Downloads\Estimates\Estimates\prototype\backend
.venv\Scripts\python.exe run.py
```

Then open **http://127.0.0.1:8000/app/** and sign in with any seeded email (e.g.
`preetham@riversideav.com`) and **any password** (auth is a front-end gate).

Other URLs: **/docs** (Swagger, try every endpoint), **/redoc**, **/health**.

> PowerShell notes: it does NOT support `&&` — run commands on separate lines.
> If venv is missing: `python -m venv .venv` then `.venv\Scripts\python.exe -m pip install -r requirements.txt`.
> The repo currently runs on **Python 3.14** (that's why requirements use version
> floors, not pins — pinned older versions lacked 3.14 wheels).

**Reset the database** (reseed from prototype constants): stop the server, delete
`backend\estimates.db`, restart.

**Stop a detached server on :8000** (uvicorn can detach on Windows):
```
for /f "tokens=5" %p in ('netstat -ano ^| findstr :8000 ^| findstr LISTENING') do taskkill /PID %p /F
```

---

## 4. Backend architecture

- **Stack:** FastAPI + SQLAlchemy 2.0 + SQLite + Pydantic v2, served by uvicorn.
- **10 tables** (see `models.py`): `categories`, `products`, `suppliers`, `clients`,
  `locations`, `cover_images`, `proposals`, `users`, `group_perms`, `config`.
- **55 API endpoints** + the static app at `/app`. Full table of them is in
  `backend/README.md`.
- **Seeding:** on startup, if the DB is empty, `seed.py` loads everything from
  `seed_data.py` + `constants.py`. This is the exact seed data from the prototype.

### Key design decision — proposals store a JSON `record`
The prototype's builder edits ONE deeply-nested object per proposal (areas → options
→ items → children, pricing buckets, tax, description, terms, history). That object
*is* the proposal. So the `proposals` table keeps list/sort columns relationally
(id, title, customer, owner, status, dates, value) **plus** the whole builder record
as a JSON column. This mirrors the prototype's `PROPOSAL_RECORDS` map exactly.

### The index `value` is NOT the computed total
Important subtlety: a proposal's index `value` (what the list shows, e.g.
$13,897.63) is **independent seed data**, not the builder's computed total. Many
drafts carry a headline value while their line items are unpriced (sell = 0). So
`PUT /proposals/sync` **stores the value the frontend sends** rather than recomputing
it. The live computed total is always separately available via `GET /proposals/{id}`
→ `totals`. (This was a real bug fixed during integration — don't re-introduce a
recompute-on-sync.)

---

## 5. The pricing engine (`app/pricing.py`) — reproduce EXACTLY

Ported verbatim from the prototype's `pricingTotals` / `profitTotals`. Constants:
`DEFAULT_COST_RATIO = 0.715`, `DEFAULT_TAX_RATE = 0.0725`.

- **Three buckets** — `parts` / `labor` / `fees`. Bucket is decided by the product's
  catalog category: `co-labor` → labor, `co-fees` → fees, everything else → parts.
  Never stored on the line.
- A line's worth = `qty × sell`. **Attachments** (`children`) are ONE level deep and
  each contributes `qty × sell` on its own; the `combine` flag only moves where a
  subtotal is *displayed*, never the amount.
- Only an area's **selected option** (`area.options[area.option]`) is quoted —
  options are alternatives, not additions.
- **Per-bucket discount** `{mode: 'fixed'|'pct', value}`: `pct` = % of bucket gross,
  `fixed` = dollars; clamped to `[0, gross]`. **Labor is NOT discountable** (its
  bucket discount is ignored).
- **Tax** applies to each taxed bucket's **net** (post-discount): `net × rate` when
  `tax.on[bucket]` is true.
- **Total = subtotal + tax.** Profit revenue = net (tax excluded); cost per unit =
  explicit `cost` if present else `price × 0.715`; margin % floored at −100%.

**Golden test:** proposal **#328** (the one worked example with real line items)
totals **$64,452.96** (gross 60,096 → tax @7.25% 4,356.96). Frontend and backend
must agree on this.

---

## 6. The frontend↔backend integration (`frontend/integration.js`)

The prototype's own header says its data seams are the top-of-file constants, "each
read by a view function and nothing else, so replacing a constant with a fetch is a
local change." The integration does exactly that with **two hooks and zero forks**
of the app's ~10k lines (the only edit to the HTML is one `<script>` include at the
end):

- **HYDRATE** — on sign-in, `integration.js` fetches every collection
  (`/catalog/*`, `/clients`, `/settings/*`, `/proposals/full`) and fills the
  prototype's in-memory stores **in place** — `PRODUCTS`, `CATEGORIES`, `PROPOSALS`,
  `PROPOSAL_RECORDS`, `USERS`, `CLIENTS`/`LOCATIONS`, `SUPPLIERS`, `COMPANY_DATA`,
  `COMPANY_TAX`, `CATALOG_SETTINGS`, `PROPOSAL_DEFAULTS`, `GROUP_PERMS` — then
  re-renders. (These `const` bindings are global; arrays/objects/Maps are mutated in
  place, never reassigned.)
- **MIRROR** — `window.render` is wrapped so after any change the app makes, a
  debounced (700 ms) diff pushes just the changed section back: proposals →
  `PUT /proposals/sync` (full upsert + delete-reconcile), settings → `PUT
  /settings/{tax,catalog,proposals}`, users → `PUT /settings/users/sync`, clients →
  `PUT /clients/sync`, company items → `PUT /catalog/company-products/sync`, group
  perms → `PUT /settings/groups/{g}/perms`. One hook captures every mutation.

**Fail-safe:** if the backend is unreachable, hydrate fails and mirroring stays OFF,
so the app runs on its in-memory seed (like the standalone prototype) and never
overwrites the backend with seed data. Guard flags: `booting`, `online`.

**Bootstrap subtlety (already handled):** the prototype generates rich demo areas
for non-#328 proposals on the client; the backend seeds those as empty drafts. So
`hydrate` only caches a backend record when it has areas; empty ones are left for the
prototype's own `proposalRecord()` to generate, and the mirror then persists them
(the snapshot baseline is taken from the RAW backend records so the generated ones
count as a change and get pushed once). Debug handle in the browser console:
`window.__ESTIMATES_BACKEND__` (`.status()`, `.hydrate()`, `.mirror()`, `.base`).

### Integration-specific backend endpoints (added for the mirror)
`GET /proposals/full` (rows+records+totals in one call), `PUT /proposals/sync`,
`PUT /settings/users/sync`, `PUT /clients/sync`, `PUT /catalog/company-products/sync`.
All `/sync` endpoints upsert the supplied set and delete anything not in it. They are
declared BEFORE the `/{id}` routes so the literal paths aren't captured by the int
path param.

---

## 7. Current status — what works (verified in a real browser)

✅ Backend: 55 endpoints, seeds cleanly, Swagger at /docs.
✅ App served same-origin at /app/ (StaticFiles serves `index.html`).
✅ Hydrate: Catalog, Proposals list, Settings all render LIVE backend data, no console errors.
✅ Proposal CRUD through the UI persists: create (18→19), edit line item, delete (reconciles).
✅ **Reload persistence** confirmed twice (change survives because it loads from backend).
✅ Settings persist (e.g. tax rate change round-trips).
✅ Index values preserved (e.g. #323 = $13,897.63) while demo areas also persist.
✅ #328 totals $64,452.96 identically on frontend and backend.

---

## 8. Open decisions / next steps (where to resume)

The user was offered these and hasn't chosen yet:

1. **Pre-price the demo proposals.** Non-#328 proposals generate *unpriced* line
   items (sell = 0), faithful to the prototype but they open with $0 builder totals.
   Could enrich the backend seed (or the generator) to price them so builder totals
   match their headline index values.
2. **Wire sign-in to the backend.** Auth is currently a front-end-only gate (any
   password works). `POST /auth/login` and `GET /auth/session` exist on the backend
   and an `X-User-Email` header selects the acting user, but the UI's sign-in form
   doesn't call them yet. Real auth (tokens/OIDC) is a production to-do.
3. **Single-source the frontend.** `backend/frontend/index.html` is a COPY of the
   design source; edits to the original don't auto-appear. Option: point StaticFiles
   directly at `…/av-catalog-design-system/prototype` instead of keeping a copy.

Other production hardening not yet done: real auth, Alembic migrations (SQLite won't
auto-migrate column changes — currently you delete `estimates.db` to reschema),
self-hosting the Source Sans 3 font, locking CORS (`ESTIMATES_CORS_ORIGINS`), and
moving the AV-iQ credentials out of `config.py` into env/.env.

---

## 9. Gotchas that will bite you (learned the hard way)

- **SQLAlchemy JSON columns don't track in-place mutation.** After mutating
  `proposal.record` (a JSON column), you MUST call
  `flag_modified(p, "record")` or the change is never written. See `proposals.py`
  `_recompute_value` / `sync_proposals`. This caused a silent no-op bug.
- **StaticFiles(html=True) serves `index.html`, not `Estimates.html`.** That's why
  the served file was renamed to `index.html`. The `<script src="integration.js">`
  include must remain at the end.
- **PowerShell 5.1 has no `&&`.** Give the user one command per line.
- **uvicorn can detach on Windows** — the launching shell may report "exited" while
  the server keeps listening on :8000. Verify with `curl /health`; kill by port.
- **Python 3.14 is new** — use dependency floors, not pins.
- **Route order:** literal paths (`/proposals/full`, `/proposals/sync`) must be
  declared before `/{proposal_id:int}` or they 422.

---

## 10. How to verify the app is healthy after you pick it up

```
# 1. start it
cd backend && .venv\Scripts\python.exe run.py
# 2. these should all return 200 / sensible JSON:
#    http://127.0.0.1:8000/health
#    http://127.0.0.1:8000/app/                 (the UI)
#    http://127.0.0.1:8000/docs                 (Swagger)
#    http://127.0.0.1:8000/proposals/328        → totals.total == 64452.96
# 3. in the app: sign in, edit a line item on any proposal, reload → change persists.
```

If `/proposals/328` totals 64,452.96 and an edit survives a reload, the whole stack
(pricing engine + persistence + integration) is working.

---

_Handoff generated at the end of an integration session. The backend README
(`backend/README.md`) has the exhaustive per-endpoint reference; this file is the
orientation + resume guide._
