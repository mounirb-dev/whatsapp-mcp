"""Username + password sign-in for the web UI.

The account lives in the store's key-value table, the password as a scrypt
hash. A successful sign-in mints an ordinary full-access session token in the
same `token.` namespace the rest of the server already honours, so the
middleware needs no second notion of "logged in" and `/logout` revokes it
with everything else.

The account is seeded from WA_LOGIN_USER / WA_LOGIN_PASSWORD at startup; the
environment stays the source of truth, so changing the variable changes the
password.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

SESSION_TTL = 30 * 86400
MAX_FAILURES = 5
LOCKOUT_SECONDS = 300

_SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)
_DUMMY_SALT = b"\x00" * 16

_failures: dict[str, list[float]] = {}


def _key(username: str) -> str:
    return f"login.user.{username.strip().lower()}"


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)


async def ensure_account(store, username: str, password: str) -> None:
    """Create the account, or update it when the password in the environment changed."""
    username = username.strip()
    if not username or not password:
        return
    row = await store.get_kv(_key(username))
    if row:
        salt = bytes.fromhex(row["salt"])
        if hmac.compare_digest(_hash(password, salt).hex(), row["hash"]):
            return
    salt = secrets.token_bytes(16)
    await store.put_kv(_key(username), {
        "username": username, "salt": salt.hex(),
        "hash": _hash(password, salt).hex(), "created": time.time()})


def locked(client: str, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    recent = [t for t in _failures.get(client, []) if now - t < LOCKOUT_SECONDS]
    _failures[client] = recent
    return len(recent) >= MAX_FAILURES


async def sign_in(store, username: str, password: str, client: str) -> str | None:
    """Return a session token for a valid username and password, else None."""
    if locked(client):
        return None
    row = await store.get_kv(_key(username)) if username.strip() else None
    # Hash even for an unknown user so timing does not reveal which exist.
    salt = bytes.fromhex(row["salt"]) if row else _DUMMY_SALT
    candidate = _hash(password, salt).hex()
    if not row or not hmac.compare_digest(candidate, row["hash"]):
        _failures.setdefault(client, []).append(time.time())
        return None
    _failures.pop(client, None)
    token = secrets.token_urlsafe(32)
    await store.put_kv(f"token.{token}", {
        "token": token, "client_id": "login", "scopes": ["all"],
        "subject": row["username"], "expires_at": time.time() + SESSION_TTL})
    return token
