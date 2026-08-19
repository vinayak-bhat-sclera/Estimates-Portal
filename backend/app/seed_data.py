"""Seed rows transcribed from the prototype constants (PRODUCTS, COMPANY_DATA,
CLIENTS, LOCATIONS, USERS, PROPOSALS, COVER_IMAGES, STOCK_IMAGES, SUPPLIERS)."""
from __future__ import annotations

from .constants import ME, WORKED_PROPOSAL_ID

# ── AV-iQ seed demo products (PRODUCTS) ─────────────────────────────────────────
PRODUCTS = [
    {"id": "p1", "mfr": "NEC", "name": "P525UL Laser Projector, 5200 lumens", "sku": "NEC-P525UL", "price": 4299, "msrp": 5199, "cost": 3010, "stock": "in", "qty": 34, "cat": "projectors", "icon": "ic-display", "lead": "5–7 days"},
    {"id": "p2", "mfr": "Crestron", "name": "DM-NVX-360 4K60 4:4:4 HDR Network AV Encoder/Decoder", "sku": "DM-NVX-360", "price": 1845, "msrp": 2100, "cost": 1290, "stock": "in", "qty": 128, "cat": "control", "icon": "ic-hub", "lead": "2–3 days"},
    {"id": "p3", "mfr": "Biamp", "name": "TesiraFORTÉ AVB VT4 Digital Signal Processor", "sku": "BIA-TF-AVB-VT4", "price": 3480, "msrp": 3990, "cost": 2436, "stock": "low", "qty": 4, "cat": "audio", "icon": "ic-speaker", "lead": "10–14 days"},
    {"id": "p4", "mfr": "Extron", "name": "DTP2 T 211 Twisted Pair Transmitter", "sku": "EXT-DTP2-T211", "price": 690, "msrp": 795, "cost": 483, "stock": "in", "qty": 212, "cat": "control", "icon": "ic-cable", "lead": "2–3 days"},
    {"id": "p5", "mfr": "Chief", "name": "RPA-U Universal Projector Ceiling Mount", "sku": "CHF-RPAU", "price": 189, "msrp": 229, "cost": 132, "stock": "in", "qty": 480, "cat": "mounts", "icon": "ic-rack", "lead": "1–2 days"},
    {"id": "p6", "mfr": "Shure", "name": "MXA920 Ceiling Array Microphone, square", "sku": "SHR-MXA920-S", "price": 4150, "msrp": 4795, "cost": 2905, "stock": "in", "qty": 22, "cat": "audio", "icon": "ic-mic", "lead": "7–10 days"},
    {"id": "p7", "mfr": "Epson", "name": "PowerLite L520U 3LCD Laser Projector", "sku": "EPS-L520U", "price": 3849, "msrp": 4299, "cost": 2694, "stock": "in", "qty": 18, "cat": "projectors", "icon": "ic-display", "lead": "5–7 days"},
    {"id": "p8", "mfr": "QSC", "name": "Q-SYS Core 110f Integrated Processor", "sku": "QSC-CORE110F", "price": 5290, "msrp": 5990, "cost": 3703, "stock": "in", "qty": 9, "cat": "audio", "icon": "ic-hub", "lead": "14–21 days"},
    {"id": "p9", "mfr": "Samsung", "name": 'QM55C 55" 4K UHD Commercial Display', "sku": "SAM-QM55C", "price": 1120, "msrp": 1349, "cost": 784, "stock": "in", "qty": 64, "cat": "displays", "icon": "ic-display", "lead": "3–5 days"},
    {"id": "p10", "mfr": "Atlona", "name": "AT-OME-MS52W 5×2 Multiformat Matrix Switcher", "sku": "ATL-OME-MS52W", "price": 2240, "msrp": 2599, "cost": 1568, "stock": "out", "qty": 0, "cat": "control", "icon": "ic-hub", "lead": "Backordered"},
    {"id": "p11", "mfr": "Middle Atlantic", "name": "ERK-4425 44RU Rack Enclosure", "sku": "MID-ERK4425", "price": 1680, "msrp": 1899, "cost": 1176, "stock": "low", "qty": 3, "cat": "mounts", "icon": "ic-rack", "lead": "10–14 days"},
    {"id": "p12", "mfr": "Kramer", "name": "VS-211XS 4K60 HDMI Auto Switcher", "sku": "KRM-VS211XS", "price": 545, "msrp": 649, "cost": 382, "stock": "disc", "qty": 0, "cat": "control", "icon": "ic-cable", "lead": "Discontinued"},
]

# AV-iQ seed categories (CATEGORIES) — count is the marketing tally.
AVIQ_CATEGORIES = [
    {"id": "displays",   "name": "Displays",   "count": 12408, "icon": "ic-display"},
    {"id": "projectors", "name": "Projectors", "count": 3182,  "icon": "ic-display"},
    {"id": "audio",      "name": "Audio",      "count": 8241,  "icon": "ic-speaker"},
    {"id": "control",    "name": "Control",    "count": 4118,  "icon": "ic-hub"},
    {"id": "mounts",     "name": "Mounts",     "count": 6902,  "icon": "ic-rack"},
]

# ── Company catalog (COMPANY_DATA) ──────────────────────────────────────────────
COMPANY_CATEGORIES = [
    {"id": "co-custom", "name": "Custom Parts", "icon": "ic-rack"},
    {"id": "co-labor",  "name": "Labor",        "icon": "ic-settings"},
    {"id": "co-fees",   "name": "Fees",         "icon": "ic-doc"},
]

COMPANY_PRODUCTS = [
    {"id": "co-p1", "cat": "co-custom", "mfr": "Riverside AV", "sku": "CUS-RACK-12U", "name": "Custom 12U equipment rack, powder-coated", "price": 1450, "icon": "ic-rack", "blurb": "Fabricated to site drawings. Lead time quoted per job."},
    {"id": "co-p2", "cat": "co-custom", "mfr": "Riverside AV", "sku": "CUS-PLATE-WALL", "name": "Custom wall plate, engraved", "price": 185, "icon": "ic-cable", "blurb": "Brushed stainless, laser-engraved to the room schedule."},
    {"id": "co-p3", "cat": "co-custom", "mfr": "Riverside AV", "sku": "CUS-BRKT-PROJ", "name": "Custom projector mount bracket", "price": 640, "icon": "ic-rack", "blurb": "Structural bracket for non-standard ceiling voids."},
    {"id": "co-p4", "cat": "co-labor", "mfr": "Riverside AV", "sku": "LAB-INSTALL", "name": "Installation technician, per hour", "price": 95, "icon": "ic-settings", "blurb": "Standard rate. Overtime and weekend rates quoted separately."},
    {"id": "co-p5", "cat": "co-labor", "mfr": "Riverside AV", "sku": "LAB-PROG", "name": "Control system programming, per hour", "price": 165, "icon": "ic-settings", "blurb": "Crestron, Q-SYS and Extron programming."},
    {"id": "co-p6", "cat": "co-labor", "mfr": "Riverside AV", "sku": "LAB-COMMISSION", "name": "Commissioning and handover, per day", "price": 1200, "icon": "ic-check-circle", "blurb": "Includes client walkthrough and as-built documentation."},
    {"id": "co-p7", "cat": "co-fees", "mfr": "Riverside AV", "sku": "FEE-FREIGHT", "name": "Freight and delivery", "price": 340, "icon": "ic-doc", "blurb": "Palletised delivery to site. Tail-lift charged separately."},
    {"id": "co-p8", "cat": "co-fees", "mfr": "Riverside AV", "sku": "FEE-PERMIT", "name": "Permit and inspection fee", "price": 275, "icon": "ic-doc", "blurb": "Local authority permit where required by the install."},
    {"id": "co-p9", "cat": "co-fees", "mfr": "Riverside AV", "sku": "FEE-WARRANTY-EXT", "name": "Extended warranty, 2 years", "price": 890, "icon": "ic-shield", "blurb": "Extends parts and labour cover beyond the manufacturer term."},
]

# ── Suppliers (SUPPLIERS) ───────────────────────────────────────────────────────
SUPPLIERS = [
    {"n": "1 SOUND"}, {"n": "1sourcevideo"}, {"n": "888VoIP"},
    {"n": "Acuity Brands Lighting (Lithonia, etc.)"}, {"n": "ADI (Canada)"},
    {"n": "ADI (USA)", "api": "V9858"}, {"n": "AEI Communications"}, {"n": "Alarm.Com"},
    {"n": "Almo", "level": "Residential", "updated": "Jul 29, 2026"}, {"n": "Amazon"},
    {"n": "Ametek SurgeX", "level": "Standard", "updated": "Jul 04, 2026"},
    {"n": "Atlona", "level": "Standard Dealer (Silver)", "updated": "Sep 09, 2025"},
    {"n": "Audio America/Next Level Distribution", "pending": True}, {"n": "Avigilon"},
    {"n": "B&H"}, {"n": "Barco"}, {"n": "Biamp"}, {"n": "Bosch Security"},
    {"n": "Chief (Legrand AV)", "level": "Tier 2", "updated": "Mar 18, 2026"},
    {"n": "Crestron", "api": "C4417"}, {"n": "Da-Lite"}, {"n": "Datavideo"},
    {"n": "Digital Watchdog"}, {"n": "D-Tools"}, {"n": "Exertis Almo"},
    {"n": "Extron", "level": "Authorized Dealer", "updated": "Jan 22, 2026"},
    {"n": "Genelec"}, {"n": "Hall Technologies"},
    {"n": "Herman Pro AV", "level": "Standard Dealer (Gold)", "updated": "Aug 11, 2026"},
    {"n": "Ingram Micro", "api": "IM2290"}, {"n": "Jands"}, {"n": "Key Digital"},
    {"n": "Kramer Electronics"}, {"n": "Legrand AV"}, {"n": "Lowell Manufacturing"},
    {"n": "Middle Atlantic"}, {"n": "Netgear (AV Line)"}, {"n": "Peerless-AV"},
    {"n": "QSC", "level": "Q-SYS Partner", "updated": "Feb 05, 2026"},
    {"n": "Samsung Display"}, {"n": "Shure"}, {"n": "Snap One", "pending": True},
    {"n": "Tripp Lite"},
]

# ── Clients & locations (CLIENTS, LOCATIONS) ────────────────────────────────────
CLIENTS = [
    {"id": "c1",  "kind": "person",  "first": "Nilax",  "last": "Patel", "company": "", "email": "nilax.patel@example.com", "phone": "(847) 555-0142"},
    {"id": "c2",  "kind": "person",  "first": "Amit",   "last": "Patel", "company": "Wingstop", "email": "amit@wingstop-mn.example.com", "phone": "(612) 555-0188"},
    {"id": "c3",  "kind": "person",  "first": "Kamran", "last": "Gaba",  "company": "Bar Louie", "email": "kgaba@barlouie.example.com", "phone": "(630) 555-0119"},
    {"id": "c4",  "kind": "person",  "first": "Brad",   "last": "Hribar", "company": "", "email": "brad.hribar@example.com", "phone": "(630) 555-0177"},
    {"id": "c5",  "kind": "company", "first": "", "last": "", "company": "Riverside School District", "email": "facilities@riverside.example.org", "phone": "(847) 555-0100"},
    {"id": "c6",  "kind": "company", "first": "", "last": "", "company": "Northside Medical Group", "email": "projects@northsidemed.example.com", "phone": "(312) 555-0164"},
    {"id": "c7",  "kind": "company", "first": "", "last": "", "company": "Lakeview Corporate", "email": "workplace@lakeview.example.com", "phone": "(312) 555-0155"},
    {"id": "c8",  "kind": "company", "first": "", "last": "", "company": "Cedar Park Library", "email": "admin@cedarparklib.example.org", "phone": "(512) 555-0133"},
    {"id": "c9",  "kind": "company", "first": "", "last": "", "company": "Harbour Point Hotel", "email": "events@harbourpoint.example.com", "phone": "(206) 555-0146"},
    {"id": "c10", "kind": "company", "first": "", "last": "", "company": "Fairfield District Office", "email": "clerk@fairfield.example.gov", "phone": "(203) 555-0171"},
]

LOCATIONS = [
    {"id": "l1",  "client": "c1",  "street": "303 E. Kensington Road", "suite": "", "city": "Mount Prospect", "state": "Illinois", "country": "United States", "postal": "60070", "def_location": True, "def_billing": True},
    {"id": "l2",  "client": "c1",  "street": "500 Maple House", "suite": "Unit 4", "city": "Arlington Heights", "state": "Illinois", "country": "United States", "postal": "60004", "def_location": False, "def_billing": False},
    {"id": "l3",  "client": "c2",  "street": "4765 Country Rd 101", "suite": "", "city": "Minnetonka", "state": "Minnesota", "country": "United States", "postal": "55345", "def_location": True, "def_billing": True},
    {"id": "l4",  "client": "c3",  "street": "1 Oakbrook Center", "suite": "Suite 210", "city": "Oak Brook", "state": "Illinois", "country": "United States", "postal": "60523", "def_location": True, "def_billing": True},
    {"id": "l5",  "client": "c4",  "street": "5101 Main Street", "suite": "", "city": "Downers Grove", "state": "Illinois", "country": "United States", "postal": "60515", "def_location": True, "def_billing": True},
    {"id": "l6",  "client": "c5",  "street": "1200 Riverside Parkway", "suite": "", "city": "Riverside", "state": "Illinois", "country": "United States", "postal": "60546", "def_location": True, "def_billing": True},
    {"id": "l7",  "client": "c6",  "street": "820 N. Wells Street", "suite": "Floor 3", "city": "Chicago", "state": "Illinois", "country": "United States", "postal": "60610", "def_location": True, "def_billing": True},
    {"id": "l8",  "client": "c7",  "street": "2020 Lakeview Drive", "suite": "", "city": "Chicago", "state": "Illinois", "country": "United States", "postal": "60614", "def_location": True, "def_billing": True},
    {"id": "l9",  "client": "c8",  "street": "910 Cedar Park Boulevard", "suite": "", "city": "Cedar Park", "state": "Texas", "country": "United States", "postal": "78613", "def_location": True, "def_billing": True},
    {"id": "l10", "client": "c9",  "street": "77 Harbour Point Way", "suite": "", "city": "Seattle", "state": "Washington", "country": "United States", "postal": "98101", "def_location": True, "def_billing": True},
    {"id": "l11", "client": "c10", "street": "45 Old Post Road", "suite": "", "city": "Fairfield", "state": "Connecticut", "country": "United States", "postal": "06824", "def_location": True, "def_billing": True},
]

# ── Cover images (COVER_IMAGES + STOCK_IMAGES) ──────────────────────────────────
COVER_IMAGES = [
    {"id": "im1",  "label": "Wingstop",        "hue": 145, "client": "c2"},
    {"id": "im2",  "label": "Wingstop Wings",  "hue": 145, "client": "c2", "mark": "ring"},
    {"id": "im3",  "label": "Wingstop Crest",  "hue": 152, "client": "c2"},
    {"id": "im4",  "label": "Bar Louie",       "hue": 22,  "client": "c3"},
    {"id": "im5",  "label": "Oakbrook Center", "hue": 30,  "client": "c3", "mark": "ring"},
    {"id": "im6",  "label": "Riverside HS",    "hue": 210, "client": "c5"},
    {"id": "im7",  "label": "Riverside Aud.",  "hue": 204, "client": "c5", "mark": "ring"},
    {"id": "im8",  "label": "Kensington Road", "hue": 260, "client": "c1"},
    {"id": "im9",  "label": "Northside Med",   "hue": 190, "client": "c6"},
    {"id": "im10", "label": "Lakeview Corp",   "hue": 168, "client": "c7"},
    {"id": "im11", "label": "Crystal Air",     "hue": 200},
    {"id": "im12", "label": "TownePlace",      "hue": 350},
    {"id": "im13", "label": "Enterprise",      "hue": 120, "mark": "ring"},
    {"id": "im14", "label": "Jet’s Pizza",     "hue": 8},
    {"id": "im15", "label": "Harbour Point",   "hue": 230, "client": "c9"},
]

STOCK_IMAGES = [
    {"id": "st1", "label": "Auditorium",     "hue": 264, "mark": "ring"},
    {"id": "st2", "label": "Boardroom",      "hue": 24},
    {"id": "st3", "label": "Lecture Hall",   "hue": 186, "mark": "ring"},
    {"id": "st4", "label": "Huddle Room",    "hue": 96},
    {"id": "st5", "label": "Control Room",   "hue": 320},
    {"id": "st6", "label": "Digital Signage", "hue": 44, "mark": "ring"},
]

# ── Users (USERS) — props filled from proposal ownership at seed time ────────────
USERS = [
    {"n": ME,                      "e": "preetham@riversideav.com", "r": "Admin",     "s": "Active",    "last": "Just now",       "av": "teal"},
    {"n": "Rahul Colin Nazareth",  "e": "rahul@riversideav.com",    "r": "Estimator", "s": "Active",    "last": "40 minutes ago", "av": "violet"},
    {"n": "Punith R Shettigar",    "e": "punith@riversideav.com",   "r": "Estimator", "s": "Active",    "last": "2 hours ago",    "av": "amber"},
    {"n": "Chaithra Parvathi",     "e": "chaithra@riversideav.com", "r": "Estimator", "s": "Active",    "last": "Yesterday",      "av": "rose"},
    {"n": "Dana Whitfield",        "e": "dana@riversideav.com",     "r": "Owner",     "s": "Active",    "last": "2 minutes ago",  "av": ""},
    {"n": "Marcus Reed",           "e": "marcus@riversideav.com",   "r": "Admin",     "s": "Active",    "last": "3 hours ago",    "av": "teal"},
    {"n": "Priya Raghavan",        "e": "priya@riversideav.com",    "r": "Estimator", "s": "Active",    "last": "1 hour ago",     "av": "amber"},
    {"n": "Tomás Herrera",         "e": "tomas@riversideav.com",    "r": "Estimator", "s": "Active",    "last": "Yesterday",      "av": "violet"},
    {"n": "Anneke de Vries",       "e": "anneke@riversideav.com",   "r": "Member",    "s": "Invited",   "last": "Never",          "av": "rose"},
    {"n": "Sam Okonkwo",           "e": "sam@riversideav.com",      "r": "Read only", "s": "Suspended", "last": "3 months ago",   "av": "teal"},
]

# ── Proposal index (PROPOSALS) ──────────────────────────────────────────────────
# Riverside HS worked example name/customer (PROPOSAL).
WORKED_NAME = "Riverside HS — Auditorium AV"
WORKED_CUSTOMER = "Riverside School District"
WORKED_TAX_RATE = 0.0725
WORKED_DISCOUNT_PCT = 0.08
WORKED_FREIGHT = 1240

PROPOSALS = [
    {"created": "2026-03-14", "id": 630, "customer": "Nilax Patel", "owner": ME, "status": "draft", "value": None, "on": "2026-03-14", "mod": "2026-03-14T10:54", "title": "New Proposal"},
    {"created": "2026-01-15", "submitted": "2026-01-23", "id": 323, "customer": "Amit Patel", "owner": "Rahul Colin Nazareth", "status": "expired", "value": 13897.63, "on": "2026-02-22", "mod": "2026-03-12T16:20", "title": "Wingstop Amit"},
    {"created": "2026-01-26", "submitted": "2026-01-28", "id": 342, "customer": "Kamran Gaba", "owner": "Punith R Shettigar", "status": "submitted", "value": 3840.20, "on": "2026-01-28", "mod": "2026-03-11T09:05", "title": "Option 1 - (Audio Replacement) Bar Louie - Oak Brook, IL"},
    {"created": "2026-01-12", "submitted": "2026-01-18", "accepted": "2026-01-23", "id": 339, "customer": "Amit Patel", "owner": "Punith R Shettigar", "status": "accepted", "value": 11826.11, "on": "2026-01-23", "mod": "2026-03-09T14:41", "title": "Wingstop - 4765 Country Rd 101, Minnetonka, MN"},
    {"created": "2026-01-20", "submitted": "2026-01-29", "accepted": "2026-02-03", "id": 330, "customer": "Brad Hribar", "owner": "Chaithra Parvathi", "status": "accepted", "value": None, "on": "2026-02-03", "mod": "2026-03-07T11:18", "title": "(Additional Requirements) Mixed-Use - Downers Grove, IL"},
    {"created": "2026-01-18", "submitted": "2026-01-27", "accepted": "2026-02-02", "id": 333, "customer": "Nilax Patel", "owner": "Rahul Colin Nazareth", "status": "accepted", "value": 16457.04, "on": "2026-02-02", "mod": "2026-03-05T08:33", "title": "(Additional Requirement 3) 500 Maple House"},
    {"created": "2026-02-02", "submitted": "2026-02-11", "id": 334, "customer": "Kamran Gaba", "owner": "Punith R Shettigar", "status": "changes", "value": 7215.90, "on": "2026-02-11", "mod": "2026-03-03T15:52", "title": "Option 2 - (Video Wall) Bar Louie - Oak Brook, IL"},
    {"created": "2026-03-02", "id": WORKED_PROPOSAL_ID, "customer": WORKED_CUSTOMER, "owner": ME, "status": "draft", "value": None, "on": "2026-03-02", "mod": "2026-03-02T17:09", "title": WORKED_NAME},
    {"created": "2025-12-20", "submitted": "2026-01-08", "id": 321, "customer": "Northside Medical Group", "owner": "Chaithra Parvathi", "status": "expired", "value": 28940.00, "on": "2026-01-15", "mod": "2026-02-27T10:02", "title": "Northside Medical - Conference Center Refresh"},
    {"created": "2026-02-09", "submitted": "2026-02-19", "id": 318, "customer": "Lakeview Corporate", "owner": ME, "status": "submitted", "value": 42115.75, "on": "2026-02-19", "mod": "2026-02-25T13:47", "title": "Lakeview Corporate - Boardroom + Huddle Rooms (12)"},
    {"created": "2025-12-28", "submitted": "2026-01-04", "accepted": "2026-01-09", "id": 315, "customer": "Brad Hribar", "owner": "Rahul Colin Nazareth", "status": "accepted", "value": 9480.00, "on": "2026-01-09", "mod": "2026-02-21T09:26", "title": "Mixed-Use - Downers Grove, IL - Phase 1"},
    {"created": "2025-12-05", "submitted": "2025-12-18", "id": 309, "customer": "Cedar Park Library", "owner": "Punith R Shettigar", "status": "expired", "value": 6122.40, "on": "2025-12-30", "mod": "2026-02-18T16:55", "title": "Cedar Park Library - Meeting Room AV"},
    {"created": "2026-02-06", "id": 304, "customer": "Harbour Point Hotel", "owner": ME, "status": "draft", "value": 18770.25, "on": "2026-02-14", "mod": "2026-02-14T12:10", "title": "Harbour Point Hotel - Ballroom Audio"},
    {"created": "2025-11-28", "submitted": "2025-12-09", "accepted": "2025-12-18", "id": 298, "customer": "Fairfield District Office", "owner": "Chaithra Parvathi", "status": "accepted", "value": 34205.80, "on": "2025-12-18", "mod": "2026-02-09T14:03", "title": "Fairfield District Office - Council Chamber"},
    {"created": "2025-11-10", "submitted": "2025-11-20", "id": 291, "customer": "Northside Medical Group", "owner": "Rahul Colin Nazareth", "status": "expired", "value": 15060.00, "on": "2025-11-27", "mod": "2026-02-04T11:39", "title": "Northside Medical - Lobby Digital Signage"},
    {"created": "2025-11-02", "submitted": "2025-11-12", "accepted": "2025-11-20", "id": 287, "customer": "Lakeview Corporate", "owner": "Punith R Shettigar", "status": "accepted", "value": 21998.60, "on": "2025-11-20", "mod": "2026-01-30T15:14", "title": "Lakeview Corporate - Training Room Upgrade"},
    {"created": "2025-10-24", "submitted": "2025-11-05", "id": 280, "customer": "Nilax Patel", "owner": ME, "status": "expired", "value": 4890.15, "on": "2025-11-05", "mod": "2026-01-22T10:48", "title": "(Additional Requirement 2) 500 Maple House"},
    {"created": "2025-12-27", "submitted": "2026-01-06", "id": 274, "customer": "Riverside School District", "owner": "Chaithra Parvathi", "status": "changes", "value": 12440.00, "on": "2026-01-06", "mod": "2026-01-16T09:57", "title": "Riverside District - Gymnasium Sound Reinforcement"},
]

# The worked proposal's sections (PROPOSAL.sections) — the one record with real
# line items. Mapped into builder areas at seed time.
WORKED_SECTIONS = [
    {"name": "Display System", "items": [
        {"p": "p1", "qty": 2, "sell": 4299},
        {"p": "p5", "qty": 2, "sell": 189},
        {"p": "p9", "qty": 4, "sell": 1120},
    ]},
    {"name": "Audio System", "items": [
        {"p": "p3", "qty": 1, "sell": 3480},
        {"p": "p6", "qty": 6, "sell": 3980},
        {"p": "p8", "qty": 1, "sell": 5290},
    ]},
    {"name": "Control & Distribution", "items": [
        {"p": "p2", "qty": 4, "sell": 1845},
        {"p": "p4", "qty": 8, "sell": 690},
        {"p": "p12", "qty": 2, "sell": 545},
    ]},
]
