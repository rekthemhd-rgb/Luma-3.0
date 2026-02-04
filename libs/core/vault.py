from __future__ import annotations

from dataclasses import dataclass

from . import crypto


@dataclass
class VaultSecret:
    ciphertext: str
    key_version: str


def store_secret(value: str, key_version: str = "v1") -> VaultSecret:
    result = crypto.encrypt(value, key_version=key_version)
    return VaultSecret(ciphertext=result.ciphertext, key_version=result.key_version)


def read_secret(ciphertext: str) -> str:
    return crypto.decrypt(ciphertext)


def redact(value: str | None) -> str:
    if not value:
        return "[redacted]"
    return "[redacted]"
