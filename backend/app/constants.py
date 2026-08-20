"""Reference lists and enumerations, transcribed verbatim from Estimates.html.

These are the fixed vocabularies the UI generates its menus from — statuses,
roles, expiry options, area presets, permission rows, tax bases and so on. They
are served read-only by the ``/meta`` endpoints so a client can build the same
dropdowns the prototype does.
"""
from __future__ import annotations

# ── Identity / seed anchors ─────────────────────────────────────────────────────
ME = "Preetham Mendon"                      # the signed-in user (default owner)
WORKED_PROPOSAL_ID = 328                     # the one proposal with real line items
COMPANY_NAME = "Access Online"

COMPANY = {
    "name": "Access Online",
    "address": "1400 W. Devon Avenue, Elk Grove Village, Illinois, United States, 60007",
    "logoLabel": "ACCESS ONLINE",
    "logoHue": 212,
}

# ── Stock status (STOCK) ────────────────────────────────────────────────────────
STOCK = {
    "in":   {"label": "In stock",     "cls": "success", "dot": "dot--success"},
    "low":  {"label": "Low stock",    "cls": "warning", "dot": "dot--warning"},
    "out":  {"label": "Out of stock", "cls": "error",   "dot": "dot--error"},
    "disc": {"label": "Discontinued", "cls": "neutral", "dot": "dot--neutral"},
}

# ── Proposal status vocabulary (PROPOSAL_STATUS) ────────────────────────────────
PROPOSAL_STATUS = {
    "draft":     {"label": "Draft",            "dot": "dot--neutral", "badge": "neutral", "stamp": "Last modified",     "group": "progress", "event": "Set Draft"},
    "expired":   {"label": "Expired",          "dot": "dot--neutral", "badge": "neutral", "stamp": "Expired",           "group": "",         "event": "Expired"},
    "submitted": {"label": "Submitted",        "dot": "dot--warning", "badge": "warning", "stamp": "Submitted",         "group": "progress", "event": "Submitted"},
    "changes":   {"label": "Changes Required", "dot": "dot--warning", "badge": "warning", "stamp": "Changes requested", "group": "progress", "event": "Changes Required"},
    "accepted":  {"label": "Accepted",         "dot": "dot--success", "badge": "success", "stamp": "Accepted",          "group": "won",      "event": "Accepted"},
    "declined":  {"label": "Declined",         "dot": "dot--error",   "badge": "error",   "stamp": "Declined",          "group": "",         "event": "Declined"},
    "completed": {"label": "Completed",        "dot": "dot--strong",  "badge": "strong",  "stamp": "Completed",         "group": "won",      "event": "Completed"},
}
PROPOSAL_STATUSES = list(PROPOSAL_STATUS.keys())

# Which segmented-control tab a status counts towards.
PROPOSAL_TABS = ["all", "progress", "won"]
PROPOSAL_SORTS = ["mine", "modified", "value", "number"]

# ── Roles, groups & permissions ─────────────────────────────────────────────────
ROLES = ["Owner", "Admin", "Estimator", "Member", "Read only"]

USER_STATUSES = ["Active", "Invited", "Suspended"]

USER_GROUPS = [
    {"id": "Manager",    "desc": "Owner or top level team member"},
    {"id": "Office",     "desc": "Admin or operational team member"},
    {"id": "Sales",      "desc": "Revenue generating proposal builder"},
    {"id": "Technician", "desc": "Installer or programmer"},
    {"id": "Other",      "desc": "All other team members"},
]
GROUP_IDS = [g["id"] for g in USER_GROUPS]

ROLE_TO_GROUP = {
    "Owner": "Manager", "Admin": "Office", "Estimator": "Sales",
    "Member": "Other", "Read only": "Other",
}

ITEM_VISIBILITY = ["All Catalog Items", "Authorized & Preferred Brands", "Preferred Brands Only"]
PROPOSAL_VISIBILITY = ["All Proposals", "Only Those Linked to User"]

# PERM_GROUPS — the current group-based permission model.
PERM_GROUPS = [
    {"id": "catalog", "label": "Catalog", "rows": [
        {"k": "itemVis", "label": "Item Visibility", "kind": "choice", "options": ITEM_VISIBILITY,
         "info": "Which of the catalog this person can see at all. Everything below is narrower than this."},
        {"k": "viewSell", "label": "View Sell Price & MSRP", "kind": "toggle", "crossRef": True,
         "info": "The prices a customer would see. Without this, items appear with no money on them."},
        {"k": "viewCost", "label": "View Costs & Profit", "kind": "toggle", "crossRef": True,
         "info": "What the company pays and what it makes. One setting — turning it off here turns it off everywhere."},
        {"k": "manageSuppliers", "label": "Manage Suppliers & Costs", "kind": "toggle", "under": "viewCost",
         "info": "Change supplier terms and the cost prices behind them. Requires being able to see costs."},
        {"k": "editItems", "label": "Create & Edit Items", "kind": "toggle",
         "info": "Add company items and edit the ones already there."},
        {"k": "manageApproved", "label": "Manage Approved Items", "kind": "toggle", "under": "editItems",
         "info": "Decide which items the rest of the company is allowed to quote."},
    ]},
    {"id": "proposals", "label": "Proposals", "rows": [
        {"k": "propVis", "label": "Proposal Visibility", "kind": "choice", "options": PROPOSAL_VISIBILITY,
         "info": "Whose proposals this person can open — everybody’s, or only the ones they are on."},
        {"k": "viewSell", "label": "View Sell Price & MSRP", "kind": "toggle", "crossRef": True,
         "info": "The prices a customer would see. Without this, lines appear with no money on them."},
        {"k": "viewCost", "label": "View Costs & Profit", "kind": "toggle", "crossRef": True,
         "info": "Cost, margin and the profit analysis. One setting — turning it off here turns it off everywhere."},
        {"k": "editProposals", "label": "Create & Edit Proposals", "kind": "toggle",
         "info": "Build proposals and change the ones they can see."},
        {"k": "aiBuilder", "label": "Enable AI Proposal Builder", "kind": "toggle", "under": "editProposals",
         "info": "Draft a proposal from a description. Requires being able to create proposals."},
    ]},
]

# Suggested grants per group (GROUP_SUGGESTED).
GROUP_SUGGESTED = {
    "Manager":    {"all": True},
    "Office":     {"all": True},
    "Sales":      {"on": ["viewSell", "viewCost", "editProposals", "aiBuilder"]},
    "Technician": {"on": ["viewCost", "editItems"]},
    "Other":      {"on": []},
}

# Legacy role×permission matrix (PERMS) — used by the #/permissions route.
PERMS = [
    {"group": "Catalog", "items": [
        {"k": "View products",        "g": [1, 1, 1, 1, 1]},
        {"k": "View cost prices",     "g": [1, 1, 1, 0, 0]},
        {"k": "Manage categories",    "g": [1, 1, 0, 0, 0]},
    ]},
    {"group": "Proposals", "items": [
        {"k": "View all proposals",   "g": [1, 1, 1, 0, 1]},
        {"k": "Create proposal",      "g": [1, 1, 1, 1, 0]},
        {"k": "Apply discount > 15%", "g": [1, 1, 0, 0, 0], "needs": "View all proposals"},
        {"k": "Approve proposal",     "g": [1, 1, 0, 0, 0], "needs": "View all proposals"},
        {"k": "Send to customer",     "g": [1, 1, 1, 0, 0]},
    ]},
    {"group": "Settings", "items": [
        {"k": "Manage users",         "g": [1, 1, 0, 0, 0]},
        {"k": "Manage API keys",      "g": [1, 0, 0, 0, 0]},
        {"k": "View audit log",       "g": [1, 1, 0, 0, 0]},
    ]},
]

# ── Proposal builder vocabularies ───────────────────────────────────────────────
EXPIRY_OPTIONS = [
    {"id": "date", "label": "Set a Date", "rule": True},
    {"id": "d7",   "label": "7 Days After Submission"},
    {"id": "d14",  "label": "14 Days After Submission"},
    {"id": "d30",  "label": "30 Days After Submission"},
    {"id": "d60",  "label": "60 Days After Submission"},
    {"id": "d90",  "label": "90 Days After Submission"},
    {"id": "none", "label": "No Expiry"},
]

AREA_PRESETS = [
    {"group": "Systems", "options": [
        "Audio System", "Video System", "Surveillance System", "Access Control System",
        "Control System", "Conferencing System", "Digital Signage", "Paging & Intercom",
        "Lighting Control", "Network & Infrastructure", "Structured Cabling", "Rack & Power",
    ]},
    {"group": "Areas", "options": [
        "Lobby", "Reception", "Break Room", "Cafeteria", "Conference Room", "Boardroom",
        "Huddle Room", "Training Room", "Classroom", "Auditorium", "Open Office",
        "Private Office", "Corridor", "Warehouse", "Gymnasium", "Outdoor",
    ]},
]

# The milestone dictionary (MILESTONES) — what each history event carries.
MILESTONES = {
    "Created":           {},
    "Cloned":            {"tone": "link"},
    "Client Assigned":   {"tone": "link"},
    "Location Assigned": {},
    "Line Items Added":  {},
    # No "Saved". The frontend build dropped it deliberately — saving is what the app
    # does continuously while a proposal is worked on, not a milestone, and the
    # header's own "Saved just now" indicator is where it belongs. Autosave still
    # writes a restorable snapshot; it just does not write a log line.
    #
    # "Reverted" is written when an earlier revision is put back, and carries the same
    # two actions as the submission it restored — it is now the proposal's current
    # state, and a revert made in error has to be recoverable the same way.
    "Reverted":          {"doc": True, "restore": True},
    "Set Draft":         {},
    "Submitted":         {"doc": True, "restore": True, "detail": "Mark as submitted"},
    "Changes Required":  {"doc": True, "restore": True, "detail": "Client requested changes"},
    "Accepted":          {"doc": True, "mood": "success"},
    "Expired":           {"detail": "No response from the client"},
    "Declined":          {"doc": True, "mood": "danger"},
    "Completed":         {"doc": True, "mood": "strong"},
    "Archived":          {},
}

# ── Settings vocabularies ───────────────────────────────────────────────────────
SETTINGS_SECTIONS = [
    {"id": "profile",   "label": "My Profile"},
    {"id": "users",     "label": "Users"},
    {"id": "groups",    "label": "User Groups"},
    {"id": "tax",       "label": "Sales Tax"},
    {"id": "catalog",   "label": "Catalog"},
    {"id": "proposals", "label": "Proposals"},
]

TAX_BASES = [
    {"id": "client",  "label": "Dynamically by Client Location"},
    {"id": "company", "label": "By My Company Location"},
    {"id": "manual",  "label": "Manually"},
]

PDF_SIZES = [
    'Letter (8.5" x 11")', 'Legal (8.5" x 14")',
    'Tabloid (11" x 17")', "A4 (210 x 297 mm)",
]

TIME_ZONES = [
    "Pacific Time (US & Canada)", "Mountain Time (US & Canada)",
    "Central Time (US & Canada)", "Eastern Time (US & Canada)",
    "Atlantic Time (Canada)", "UTC", "India Standard Time",
]

INDUSTRY_RANKS = ["Primary", "Second", "Third", "Fourth", "Fifth",
                  "Sixth", "Seventh", "Eighth"]

INDUSTRIES = ["Electrical", "AV (Pro)", "AV (Residential)", "AV (12 Volt)",
              "Security & Fire", "IT & MSPs", "Plumbing", "Other"]

PRICE_BANDS = [
    {"id": "any",  "label": "Any price"},
    {"id": "u250", "label": "Under $250"},
    {"id": "b1k",  "label": "$250 – $1,000"},
    {"id": "b5k",  "label": "$1,000 – $5,000"},
    {"id": "o5k",  "label": "$5,000 and above"},
]

COUNTRIES = ["United States", "Canada", "United Kingdom", "Australia", "India"]

US_STATES = [
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut",
    "Delaware", "District of Columbia", "Florida", "Georgia", "Hawaii", "Idaho", "Illinois",
    "Indiana", "Iowa", "Kansas", "Kentucky", "Louisiana", "Maine", "Maryland", "Massachusetts",
    "Michigan", "Minnesota", "Mississippi", "Missouri", "Montana", "Nebraska", "Nevada",
    "New Hampshire", "New Jersey", "New Mexico", "New York", "North Carolina", "North Dakota",
    "Ohio", "Oklahoma", "Oregon", "Pennsylvania", "Rhode Island", "South Carolina",
    "South Dakota", "Tennessee", "Texas", "Utah", "Vermont", "Virginia", "Washington",
    "West Virginia", "Wisconsin", "Wyoming",
]

# ── Default rich-text description & terms ────────────────────────────────────────
DEFAULT_DESCRIPTION = """
<p><strong>Low voltage proposal, contains 4 parts:</strong></p>
<ol>
  <li>Audio System</li>
  <li>Video System</li>
  <li>Surveillance System</li>
  <li>IT/ Networking</li>
</ol>
<p><strong>Terms &amp; Conditions:</strong></p>
<ol>
  <li>All quotations, indication of costs and financial commitments given or made are based on the assumption of the validity of the information provided is fully accurate and correct in all circumstances.</li>
  <li>Products warranty are limited to the respective manufacturer's warranty.</li>
  <li>Once items are installed at the designated site, they are considered non-returnable.</li>
  <li>Payment Terms: 50% advance Payment for item Procurement, 50% balance to be paid prior to the Commencement of Installation.</li>
  <li>All estimates are valid for 30 days from the date of correspondence.</li>
  <li>State Tax is considered to be taken care of by the client.</li>
</ol>
""".strip()

DEFAULT_TERMS = [
    "Taxes to be Taken Care by The Client",
    "50% Advance  Balance before Completion.",
]

# ── Settings singleton defaults (seed values) ───────────────────────────────────
COMPANY_TAX = {
    "basis": "manual",                                   # client | company | manual
    "rate": 0.0725,
    "on": {"parts": False, "labor": False, "fees": False},
    "states": ["Illinois"],
}

CATALOG_SETTINGS = {
    "industries": list(INDUSTRIES),
    "brands": [],
    "sellBasis": "msrp",                                  # msrp | markup
    "markup": 40,
    "defaultCostRatio": 0.715,
}

PROPOSAL_DEFAULTS = {
    "expiry": "none",
    "currency": "USD",
    "warnLowProfit": False,
    "lowProfitMargin": 0,
    "warnNonApproved": False,
    "pdfSize": 'Letter (8.5" x 11")',
    "noPageBreaks": False,
}
