"""Passwords and session tokens.

The prototype's sign-in was a front-end gate: any password opened any account, and
the backend trusted an ``X-User-Email`` header to say who was calling. Both are gone.
This module is the primitives underneath the real thing.

**Passwords** are hashed with scrypt from the standard library — no new dependency,
memory-hard, and the parameters travel in the stored string so they can be raised
later without invalidating existing hashes. A stored value looks like::

    scrypt$16384$8$1$<salt-hex>$<hash-hex>

Verification is constant-time. A user with no password set cannot sign in at all —
``verify()`` returns False for an empty stored value rather than treating it as a
match, which is the failure mode that matters when a row is seeded without one.

**Session tokens** are random 32-byte URL-safe strings. Only their SHA-256 is
stored, so a leaked database does not hand over live sessions: the token itself
exists in the client and nowhere else. That is the same reason the login response is
the only place a token is ever returned.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

# Cost parameters. n is the memory/CPU knob — raise it, and old hashes keep working
# because every stored string carries the parameters it was made with.
_N = 16384
_R = 8
_P = 1
_DKLEN = 32
_SALT_BYTES = 16


def hash_password(password: str) -> str:
    """A self-describing scrypt hash. Never store or log the input."""
    if not password:
        raise ValueError("A password is required.")
    salt = secrets.token_bytes(_SALT_BYTES)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=_DKLEN)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    """Constant-time check of a password against a stored hash.

    False — not an exception — for anything malformed, unset, or of an unknown
    scheme. An account whose hash could not be parsed must fail closed; raising
    here would turn a bad row into a 500 and tell the caller the account exists.
    """
    if not password or not stored:
        return False
    try:
        scheme, n, r, p, salt_hex, hash_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex),
                            n=int(n), r=int(r), p=int(p), dklen=len(hash_hex) // 2)
    except (ValueError, TypeError, MemoryError):
        return False
    return hmac.compare_digest(dk.hex(), hash_hex)


def new_token() -> str:
    """The value handed to the client. Returned once, at sign-in, and never again."""
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    """What gets stored. SHA-256 is right here where bcrypt/scrypt would be wrong:
    the input is already 256 bits of entropy, so there is nothing to brute-force and
    nothing a slow hash would buy — only latency on every authenticated request."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
