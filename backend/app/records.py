"""Builder-shape factories and permission derivation — ports of blankProposal(),
makeArea()/newAreaOption(), and the permission helpers (defaultGroupPerms,
normalisePerms) from the prototype.
"""
from __future__ import annotations

import re

import itertools
from typing import Any

from . import constants as C

# Monotonic id generators for areas / options / items (match the prototype's
# a1/ao1/ai1 scheme). Module-level counters keep them unique within a process.
_area_seq = itertools.count(1)
_option_seq = itertools.count(1)
_item_seq = itertools.count(1)


def next_area_id() -> str:
    return f"a{next(_area_seq)}"


def next_option_id() -> str:
    return f"ao{next(_option_seq)}"


def next_item_id() -> str:
    return f"ai{next(_item_seq)}"


def make_item(product_id: str, qty: int = 1, sell: float = 0.0,
              children: list | None = None, combine: bool = False) -> dict[str, Any]:
    return {
        "id": next_item_id(),
        "p": product_id,
        "qty": qty,
        "sell": sell,
        "children": children or [],
        "open": True,
        "combine": combine,
    }


def new_option(label: str = "Option 1", items: list | None = None) -> dict[str, Any]:
    return {"id": next_option_id(), "label": label, "items": items or []}


def make_area(name: str = "", items: list | None = None) -> dict[str, Any]:
    return {
        "id": next_area_id(),
        "name": name or "",
        "open": True,
        "clientDesc": "",
        "note": "",
        "showDesc": False,
        "showNote": False,
        "options": [new_option("Option 1", items or [])],
        "option": 0,
    }


def blank_proposal(owner: str = C.ME, defaults: dict | None = None,
                   company_tax: dict | None = None) -> dict[str, Any]:
    """A fresh New-proposal form, reading the house defaults the way blankProposal()
    reads PROPOSAL_DEFAULTS / COMPANY_TAX."""
    d = defaults or C.PROPOSAL_DEFAULTS
    tax = company_tax or C.COMPANY_TAX
    return {
        "owner": owner,
        "expiry": d.get("expiry", "none"),
        "expiryDate": "",
        "client": None,
        "location": None,
        "history": [],
        "cover": None,
        "showAddress": True,
        "description": C.DEFAULT_DESCRIPTION,
        "terms": list(C.DEFAULT_TERMS),
        "areas": [],
        "pricing": {
            "discount": {
                "parts": {"mode": "fixed", "value": 0},
                "labor": {"mode": "fixed", "value": 0},
                "fees":  {"mode": "fixed", "value": 0},
            },
            "tax": {
                "basis": tax.get("basis", "manual"),
                "rate": tax.get("rate", 0.0725),
                "on": dict(tax.get("on", {"parts": False, "labor": False, "fees": False})),
                "asDefault": False,
            },
        },
        "detailsOpen": True,
        "coverOpen": True,
        "descOpen": True,
        "areasOpen": True,
        "profitOpen": True,
        "termsOpen": True,
    }


# ── Permission derivation (defaultGroupPerms / normalisePerms) ───────────────────
def _perm_keys() -> dict[str, dict]:
    """Every permission row keyed by ``k``, first occurrence wins (PERM_KEYS)."""
    seen: dict[str, dict] = {}
    for group in C.PERM_GROUPS:
        for row in group["rows"]:
            seen.setdefault(row["k"], row)
    return seen


PERM_KEYS = _perm_keys()


def normalise_perms(p: dict[str, Any]) -> dict[str, Any]:
    """Two rules applied after every change: locked rows are always on; a child can
    never be on while its parent is off (looped until nothing moves)."""
    for k, row in PERM_KEYS.items():
        if row.get("locked"):
            p[k] = True
    for _ in range(len(PERM_KEYS)):
        moved = False
        for k, row in PERM_KEYS.items():
            parent = row.get("under")
            if parent and not p.get(parent) and p.get(k):
                p[k] = False
                moved = True
        if not moved:
            break
    return p


def name_from_email(email: str) -> str:
    """A display name from an address — the port of the prototype's nameFromEmail().

    Used only when signing in with ``auth_required`` off, where an unknown address
    joins the directory rather than being refused. Splits on the separators people
    actually put in work addresses, so "rahul.colin-nazareth@" becomes
    "Rahul Colin Nazareth".
    """
    local = (email or "").split("@")[0]
    words = [w for w in re.split(r"[._+\-]+", local) if w]
    return " ".join(w[0].upper() + w[1:] for w in words) or (email or "")


def default_group_perms(group: str) -> dict[str, Any]:
    """What the product ships with for a group (GROUP_SUGGESTED -> a flat set)."""
    spec = C.GROUP_SUGGESTED.get(group, C.GROUP_SUGGESTED["Other"])
    out: dict[str, Any] = {}
    for k, row in PERM_KEYS.items():
        if row["kind"] == "choice":
            out[k] = (row["options"][0] if row.get("options") else "")
            continue
        if spec.get("all"):
            out[k] = k not in spec.get("off", [])
        else:
            out[k] = k in spec.get("on", [])
    return normalise_perms(out)


def count_perms(p: dict[str, Any]) -> dict[str, int]:
    """How many toggles are on (choices are not counted) — countPerms()."""
    on = total = 0
    for k, row in PERM_KEYS.items():
        if row["kind"] == "toggle":
            total += 1
            if p.get(k):
                on += 1
    return {"on": on, "total": total}


def user_group(role: str) -> str:
    """The group a role maps to (userGroup) — unknown roles land in Other."""
    if role in C.GROUP_IDS:
        return role
    return C.ROLE_TO_GROUP.get(role, "Other")


def cross_ref_note(key: str, group_id: str) -> str:
    """"Also applies to …" — generated from where a shared permission appears."""
    others = [g["label"] for g in C.PERM_GROUPS
              if g["id"] != group_id and any(r["k"] == key for r in g["rows"])]
    if not others:
        return ""
    last = others.pop()
    prefix = (", ".join(others) + " & ") if others else ""
    return f"Also applies to {prefix}{last}"
