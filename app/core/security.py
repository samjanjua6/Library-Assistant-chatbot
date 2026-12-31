from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import TYPE_CHECKING

from jose import JWTError, jwt

from .config import DATA_DIR, settings

if TYPE_CHECKING:
    from ..users.model import User


PBKDF2_ITERATIONS = 200_000


# ── Password hashing (PBKDF2-SHA256) ─────────────────────────────────────────

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    hashed = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"{salt.hex()}${hashed.hex()}"


def verify_password(plain_password: str, stored_password: str) -> bool:
    try:
        salt_hex, hash_hex = stored_password.split("$", 1)
    except ValueError:
        return False

    salt = bytes.fromhex(salt_hex)
    expected_hash = bytes.fromhex(hash_hex)
    candidate_hash = hashlib.pbkdf2_hmac(
        "sha256",
        plain_password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return hmac.compare_digest(candidate_hash, expected_hash)


# ── JWT helpers ───────────────────────────────────────────────────────────────

# Keys that were published with the source code: anyone could sign an admin token with them
PUBLISHED_KEYS = {
    "dev-secret-key-change-in-production-use-32-plus-chars",
    "change-me-to-a-long-random-secret-key-minimum-32-chars",
}
KEY_FILE = DATA_DIR / "secret_key"


@lru_cache
def signing_key() -> str:
    """SECRET_KEY, or a random key that is kept in the data folder so logins survive a restart."""
    if settings.SECRET_KEY and settings.SECRET_KEY not in PUBLISHED_KEYS:
        return settings.SECRET_KEY
    if not KEY_FILE.exists():
        KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        # Moved into place when complete, so a crash cannot leave an empty key behind
        unfinished = KEY_FILE.with_suffix(".tmp")
        with open(os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
            file.write(secrets.token_hex(32))
        os.replace(unfinished, KEY_FILE)
    key = KEY_FILE.read_text().strip()
    if len(key) < 32:
        raise RuntimeError(f"{KEY_FILE} does not contain a usable key. Delete it to create a new one.")
    return key


def token_for(user: User) -> str:
    """A login token for this user. Raising the user's token_version revokes it."""
    return create_access_token({"sub": str(user.id), "ver": user.token_version})


def create_access_token(data: dict) -> str:
    """Return a signed JWT containing *data* plus an expiry claim."""
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, signing_key(), algorithm=settings.ALGORITHM)


def decode_access_token(token: str) -> dict | None:
    """Verify and decode a JWT. Returns the payload dict, or None if invalid/expired."""
    try:
        return jwt.decode(token, signing_key(), algorithms=[settings.ALGORITHM])
    except JWTError:
        return None
