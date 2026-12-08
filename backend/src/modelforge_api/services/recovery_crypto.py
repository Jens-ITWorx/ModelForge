"""Backup-at-rest protection.

ModelForge designs no cryptography of its own: this is a thin adapter over AES-256-GCM from
`cryptography`, with a bounded streamed chunk framing so a multi-gigabyte dump never has to be
held in memory. A wrong key fails closed and leaves no partial plaintext behind.
"""

from __future__ import annotations

import base64
import hashlib
import os
import struct
from pathlib import Path
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ALGORITHM = "AES-256-GCM"
MAGIC = b"MFBK1\x00"
CHUNK_BYTES = 4 * 1024 * 1024
_NONCE_BYTES = 12
_HEADER = struct.Struct("!I")


class BackupCryptoError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class BackupCipher(Protocol):
    """Adapter boundary so a future KMS/HSM provider can replace the local key."""

    algorithm: str
    key_id: str

    def encrypt_file(self, source: Path, destination: Path) -> int: ...

    def decrypt_file(self, source: Path, destination: Path) -> int: ...


def derive_key(secret: str) -> bytes:
    """Accept either a base64 32-byte key or a passphrase hardened into one."""

    candidate = secret.strip()
    try:
        raw = base64.b64decode(candidate, validate=True)
    except (ValueError, TypeError):
        raw = b""
    if len(raw) == 32:
        return raw
    return hashlib.sha256(candidate.encode("utf-8")).digest()


class AesGcmBackupCipher:
    algorithm = ALGORITHM

    def __init__(self, secret: str, key_id: str) -> None:
        if not secret.strip():
            raise BackupCryptoError(
                "ENCRYPTION_KEY_UNAVAILABLE", "a backup encryption key is required"
            )
        self._key = derive_key(secret)
        self.key_id = key_id

    @property
    def key_fingerprint(self) -> str:
        """Identifies which key sealed a payload without exposing the key itself."""

        return hashlib.sha256(b"modelforge-backup-key" + self._key).hexdigest()[:32]

    def encrypt_file(self, source: Path, destination: Path) -> int:
        aead = AESGCM(self._key)
        written = 0
        temporary = destination.with_name(destination.name + ".partial")
        try:
            with source.open("rb") as reader, temporary.open("wb") as writer:
                writer.write(MAGIC)
                writer.write(self.key_id.encode("utf-8")[:64].ljust(64, b"\x00"))
                index = 0
                while chunk := reader.read(CHUNK_BYTES):
                    nonce = os.urandom(_NONCE_BYTES)
                    sealed = aead.encrypt(nonce, chunk, _associated(self.key_id, index))
                    writer.write(nonce)
                    writer.write(_HEADER.pack(len(sealed)))
                    writer.write(sealed)
                    written += len(chunk)
                    index += 1
            temporary.replace(destination)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return written

    def decrypt_file(self, source: Path, destination: Path) -> int:
        aead = AESGCM(self._key)
        written = 0
        temporary = destination.with_name(destination.name + ".partial")
        try:
            with source.open("rb") as reader, os.fdopen(
                os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
            ) as writer:
                if reader.read(len(MAGIC)) != MAGIC:
                    raise BackupCryptoError(
                        "DECRYPTION_FAILED", "payload is not a ModelForge encrypted backup"
                    )
                stored_key_id = reader.read(64).rstrip(b"\x00").decode("utf-8", "replace")
                index = 0
                while True:
                    nonce = reader.read(_NONCE_BYTES)
                    if not nonce:
                        break
                    if len(nonce) != _NONCE_BYTES:
                        raise BackupCryptoError("DECRYPTION_FAILED", "truncated encrypted payload")
                    header = reader.read(_HEADER.size)
                    if len(header) != _HEADER.size:
                        raise BackupCryptoError("DECRYPTION_FAILED", "truncated encrypted payload")
                    (length,) = _HEADER.unpack(header)
                    sealed = reader.read(length)
                    if len(sealed) != length:
                        raise BackupCryptoError("DECRYPTION_FAILED", "truncated encrypted payload")
                    try:
                        plaintext = aead.decrypt(
                            nonce, sealed, _associated(stored_key_id, index)
                        )
                    except InvalidTag as error:
                        raise BackupCryptoError(
                            "DECRYPTION_FAILED",
                            "encrypted backup could not be authenticated with the supplied key",
                        ) from error
                    writer.write(plaintext)
                    written += len(plaintext)
                    index += 1
            temporary.replace(destination)
        except Exception:
            # Fail closed: a wrong key must never leave readable partial plaintext behind.
            temporary.unlink(missing_ok=True)
            destination.unlink(missing_ok=True)
            raise
        return written


def _associated(key_id: str, index: int) -> bytes:
    return f"modelforge:{key_id}:{index}".encode()
