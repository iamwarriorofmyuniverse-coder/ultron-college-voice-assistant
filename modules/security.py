"""Cryptographic hashing, token generation, and validation utilities for ULTRON."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError, VerificationError
import bcrypt

import config

_ARGON2_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
)

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
REG_NO_REGEX = re.compile(r"^[A-Za-z0-9\-_/]{4,32}$")


def utc_now() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Return ISO-8601 UTC timestamp string."""
    return utc_now().isoformat()


def utc_future_iso(*, minutes: int = 0, hours: int = 0) -> str:
    """Return ISO-8601 UTC timestamp offset into the future."""
    return (utc_now() + timedelta(minutes=minutes, hours=hours)).isoformat()


def parse_iso_datetime(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 string into an aware UTC datetime."""
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    if not password:
        raise ValueError("Password cannot be empty.")
    return _ARGON2_HASHER.hash(password)


def verify_password(password: str, stored_hash: Optional[str]) -> bool:
    """Verify a password against an Argon2id (or legacy bcrypt) hash."""
    if not password or not stored_hash:
        return False
    if stored_hash.startswith("$argon2"):
        try:
            return _ARGON2_HASHER.verify(stored_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False
    if stored_hash.startswith("$2a$") or stored_hash.startswith("$2b$") or stored_hash.startswith("$2y$"):
        try:
            return bcrypt.checkpw(password.encode("utf-8"), stored_hash.encode("utf-8"))
        except ValueError:
            return False
    return False


def needs_rehash(stored_hash: Optional[str]) -> bool:
    """Return True if stored hash uses weaker parameters or legacy algorithm."""
    if not stored_hash:
        return False
    if not stored_hash.startswith("$argon2"):
        return True
    try:
        return _ARGON2_HASHER.check_needs_rehash(stored_hash)
    except InvalidHashError:
        return True


def validate_password_strength(
    password: str,
    *,
    email: str = "",
    reg_no: str = "",
) -> tuple[bool, str]:
    """Validate password complexity and block register numbers or email local-parts."""
    if not password or len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if len(password) > 128:
        return False, "Password must be 128 characters or fewer."

    normalized = password.strip().lower()
    if reg_no and reg_no.strip().lower() in normalized:
        return False, "Password cannot contain or equal your register number."
    if re.fullmatch(r"\d{7,14}", normalized):
        return False, "Numeric register numbers or plain numeric sequences cannot be used as passwords."

    if email and "@" in email:
        local_part = email.split("@", 1)[0].strip().lower()
        if len(local_part) >= 4 and local_part in normalized:
            return False, "Password cannot contain your email username."

    has_upper = any(c.isupper() for c in password)
    has_lower = any(c.islower() for c in password)
    has_digit = any(c.isdigit() for c in password)
    has_symbol = any(not c.isalnum() for c in password)

    score = sum([has_upper, has_lower, has_digit, has_symbol])
    if score < 3:
        return (
            False,
            "Password must include at least 3 of: uppercase letters, lowercase letters, numbers, and symbols.",
        )
    return True, "OK"


def generate_otp(length: int = 6) -> str:
    """Generate a cryptographically random numeric OTP."""
    return "".join(secrets.choice("0123456789") for _ in range(length))


def generate_invite_code() -> str:
    """Generate a readable, cryptographically random one-time invitation code."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    part1 = "".join(secrets.choice(alphabet) for _ in range(4))
    part2 = "".join(secrets.choice(alphabet) for _ in range(4))
    return f"ULT-{part1}-{part2}"


def generate_session_token() -> str:
    """Generate a 256-bit random session token."""
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    """Compute keyed HMAC-SHA256 digest for session tokens, OTPs, and invite codes."""
    key = config.SECRET_KEY.encode("utf-8")
    msg = raw_token.strip().encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_token_hash(raw_token: str, expected_hash: str) -> bool:
    """Verify a raw token against a stored HMAC-SHA256 digest in constant time."""
    if not raw_token or not expected_hash:
        return False
    actual = hash_token(raw_token)
    return hmac.compare_digest(actual, expected_hash)


def normalize_email(email: str) -> str:
    """Normalize email address to stripped lowercase."""
    return str(email or "").strip().lower()


def is_valid_email(email: str) -> bool:
    """Validate email syntax."""
    return bool(EMAIL_REGEX.match(normalize_email(email)))


def is_valid_reg_no(reg_no: str) -> bool:
    """Validate register number format."""
    cleaned = str(reg_no or "").strip()
    return bool(REG_NO_REGEX.match(cleaned))


def sanitize_display_text(text: str, max_length: int = 500) -> str:
    """Strip control characters and bound length for safe storage and display."""
    cleaned = "".join(ch for ch in str(text or "") if ch == "\n" or ch == "\t" or ord(ch) >= 32)
    return cleaned.strip()[:max_length]
