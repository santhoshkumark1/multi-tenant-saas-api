"""API keys: `trl_<prefix>_<secret>`. The prefix finds the row, the secret is checked
against a SHA-256 hash in constant time. Keys are shown once, at creation."""
from __future__ import annotations

import hashlib
import hmac
import secrets

PREFIX = "trl"


def generate() -> tuple[str, str, str]:
    """Return (full key to show once, prefix to store, hash to store)."""
    prefix = secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)
    return f"{PREFIX}_{prefix}_{secret}", prefix, hash_secret(secret)


def hash_secret(secret: str) -> str:
    # The secret is 256 bits of randomness, so a fast hash is fine (unlike passwords, no brute-force risk).
    return hashlib.sha256(secret.encode()).hexdigest()


def parse(key: str) -> tuple[str, str] | None:
    parts = key.split("_", 2)
    if len(parts) != 3 or parts[0] != PREFIX or not parts[1] or not parts[2]:
        return None
    return parts[1], parts[2]


def matches(secret: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_secret(secret), stored_hash)
