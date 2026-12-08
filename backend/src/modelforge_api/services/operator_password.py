from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time

HASH_PREFIX = "scrypt$32768$8$1$"
SESSION_SECONDS = 900


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _decode(value: str, length: int) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid password credential encoding")
    result = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if len(result) != length or _encode(result) != value:
        raise ValueError("Invalid password credential encoding")
    return result


def parse_password_hash(encoded: str) -> tuple[bytes, bytes]:
    # Accept only one fixed, bounded work factor; never execute attacker-selected KDF parameters.
    if len(encoded) != 83 or not encoded.startswith(HASH_PREFIX):
        raise ValueError("Invalid operator password hash")
    fields = encoded[len(HASH_PREFIX) :].split("$")
    if len(fields) != 2:
        raise ValueError("Invalid operator password hash")
    return _decode(fields[0], 16), _decode(fields[1], 32)


def hash_password(password: str) -> str:
    if not 1 <= len(password) <= 1024:
        raise ValueError("Password must contain 1 to 1024 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=32768, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32
    )
    return HASH_PREFIX + _encode(salt) + "$" + _encode(digest)


def verify_password(password: str, encoded: str) -> bool:
    salt, expected = parse_password_hash(encoded)
    if not 1 <= len(password) <= 1024:
        return False
    actual = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=32768, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32
    )
    return hmac.compare_digest(actual, expected)


def _session_key(bootstrap: str, password_hash: str) -> bytes:
    return hmac.digest(
        bootstrap.encode(), b"modelforge-password-session-v1\0" + password_hash.encode(), "sha256"
    )


def issue_session(bootstrap: str, password_hash: str, *, now: int | None = None) -> tuple[str, int]:
    issued = int(time.time()) if now is None else now
    expires = issued + SESSION_SECONDS
    body = f"{issued}.{expires}.{_encode(secrets.token_bytes(24))}"
    signature = _encode(
        hmac.digest(_session_key(bootstrap, password_hash), body.encode(), "sha256")
    )
    return f"mfpw_{body}.{signature}", expires


def verify_session(
    token: str, bootstrap: str, password_hash: str, *, now: int | None = None
) -> bool:
    if len(token) > 160 or not token.startswith("mfpw_"):
        return False
    try:
        issued_text, expires_text, nonce, signature = token[5:].split(".")
        if not re.fullmatch(r"[0-9]{1,12}", issued_text) or not re.fullmatch(
            r"[0-9]{1,12}", expires_text
        ):
            return False
        issued, expires = int(issued_text), int(expires_text)
        current = int(time.time()) if now is None else now
        if not issued <= current < expires or expires - issued != SESSION_SECONDS:
            return False
        _decode(nonce, 24)
        provided = _decode(signature, 32)
        body = f"{issued_text}.{expires_text}.{nonce}"
        expected = hmac.digest(_session_key(bootstrap, password_hash), body.encode(), "sha256")
        return hmac.compare_digest(provided, expected)
    except (ValueError, UnicodeError):
        return False
