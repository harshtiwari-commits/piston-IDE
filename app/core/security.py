"""Tokens, station-code hashing, and login rate limiting.

Token format: ``base64url(json_payload) + "." + hmac_sha256_hex``.
Payloads carry the role, expiry, and (for stations) the station id plus the
station's session epoch — bumping the epoch revokes outstanding tokens,
which is how batch changeover signs stations out (PRD §3.3).
"""

import base64
import hashlib
import hmac
import json
import secrets
import time

from app.core.config import settings

_PBKDF2_ITERATIONS = 120_000


# --------------------------------------------------------------------------
# station codes (stored only as salted PBKDF2 hashes)
# --------------------------------------------------------------------------
def generate_station_code() -> str:
    return "CR-" + secrets.token_urlsafe(9)


def station_code_lookup(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def hash_station_code(code: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", code.encode(), salt, _PBKDF2_ITERATIONS)
    return f"{salt.hex()}${digest.hex()}"


def verify_station_code(code: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        salt = bytes.fromhex(salt_hex)
    except (ValueError, AttributeError):
        return False
    digest = hashlib.pbkdf2_hmac("sha256", code.encode(), salt, _PBKDF2_ITERATIONS)
    return hmac.compare_digest(digest.hex(), digest_hex)


# --------------------------------------------------------------------------
# signed tokens
# --------------------------------------------------------------------------
def _sign(payload_b64: str) -> str:
    return hmac.new(
        settings.auth_secret.encode(), payload_b64.encode(), hashlib.sha256
    ).hexdigest()


def _make_token(payload: dict, ttl_seconds: int) -> str:
    payload = {**payload, "exp": int(time.time()) + ttl_seconds}
    raw = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{raw}.{_sign(raw)}"


def _read_token(token: str) -> dict | None:
    raw, sep, sig = token.partition(".")
    if not sep or not hmac.compare_digest(sig, _sign(raw)):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    except Exception:
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return payload


def make_admin_token() -> str:
    return _make_token({"role": "admin"}, settings.admin_token_seconds)


def read_admin_token(token: str) -> bool:
    payload = _read_token(token)
    return bool(payload and payload.get("role") == "admin")


def check_admin_password(password: str) -> bool:
    if not settings.admin_password:
        return False
    given = hashlib.sha256(password.encode()).digest()
    want = hashlib.sha256(settings.admin_password.encode()).digest()
    return hmac.compare_digest(given, want)


def make_station_token(station_id, epoch: int) -> str:
    return _make_token(
        {"role": "station", "station_id": str(station_id), "epoch": epoch},
        settings.station_token_seconds,
    )


def read_station_token(token: str) -> dict | None:
    payload = _read_token(token)
    if not payload or payload.get("role") != "station":
        return None
    return payload


# --------------------------------------------------------------------------
# tiny in-memory login rate limiter (single backend instance for the event)
# --------------------------------------------------------------------------
class LoginLimiter:
    def __init__(self, max_attempts: int = 10, window_seconds: int = 60):
        self.max_attempts = max_attempts
        self.window = window_seconds
        self._hits: dict[str, list[float]] = {}

    def blocked(self, key: str) -> bool:
        now = time.monotonic()
        hits = [t for t in self._hits.get(key, []) if now - t < self.window]
        self._hits[key] = hits
        return len(hits) >= self.max_attempts

    def record_failure(self, key: str) -> None:
        self._hits.setdefault(key, []).append(time.monotonic())

    def allow(self, key: str) -> bool:
        # Kept for compatibility: failure-based limiting.
        if self.blocked(key):
            return False
        self.record_failure(key)
        return True


login_limiter = LoginLimiter()
