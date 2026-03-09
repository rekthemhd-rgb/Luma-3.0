from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


@dataclass
class EncryptionResult:
    ciphertext: str
    key_version: str


def _get_master_key() -> bytes:
    key_b64 = os.getenv("JARVIS_MASTER_KEY")
    if not key_b64:
        raise RuntimeError("JARVIS_MASTER_KEY not set")
    key = base64.b64decode(key_b64)
    if len(key) not in {16, 24, 32}:
        raise ValueError("JARVIS_MASTER_KEY must be 16/24/32 bytes base64")
    return key


def encrypt(plaintext: str, key_version: str = "v1") -> EncryptionResult:
    key = _get_master_key()
    aesgcm = AESGCM(key)
    nonce = os.urandom(12)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)
    payload = base64.b64encode(nonce + ciphertext).decode("utf-8")
    return EncryptionResult(ciphertext=payload, key_version=key_version)


def decrypt(payload: str) -> str:
    key = _get_master_key()
    data = base64.b64decode(payload)
    nonce = data[:12]
    ciphertext = data[12:]
    aesgcm = AESGCM(key)
    plaintext = aesgcm.decrypt(nonce, ciphertext, None)
    return plaintext.decode("utf-8")


def rotate_key_stub(old_version: str, new_version: str) -> str:
    return f"Rotation from {old_version} to {new_version} is not implemented"

