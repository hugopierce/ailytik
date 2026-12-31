"""Encryption of stored secrets.

The master key lives in a file outside the database. Each tenant gets its own
derived key, and the ciphertext is bound to the tenant and the purpose, so a
value copied to another row or tenant does not decrypt.
"""

import base64
import json
import os
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = b"\x01"


class VaultError(Exception):
    pass


class Vault(Protocol):
    def seal(self, tenant_id: str, purpose: str, value: dict) -> bytes: ...
    def open(self, tenant_id: str, purpose: str, sealed: bytes) -> dict: ...


class LocalKeyVault:
    def __init__(self, master_key: bytes):
        if len(master_key) != 32:
            raise VaultError("The encryption key must be 32 bytes, base64 encoded.")
        self._master = master_key

    @classmethod
    def from_file(cls, path: str) -> "LocalKeyVault":
        try:
            with open(path, "rb") as f:
                return cls(base64.b64decode(f.read().strip(), validate=True))
        except (OSError, ValueError) as e:
            raise VaultError(f"Cannot read the encryption key at {path}: {type(e).__name__}") from None

    def _cipher(self, tenant_id: str) -> AESGCM:
        info = b"ailytik:tenant:" + str(tenant_id).encode()
        return AESGCM(HKDF(algorithm=SHA256(), length=32, salt=None, info=info).derive(self._master))

    def seal(self, tenant_id: str, purpose: str, value: dict) -> bytes:
        nonce = os.urandom(12)
        aad = f"{tenant_id}:{purpose}".encode()
        return VERSION + nonce + self._cipher(tenant_id).encrypt(nonce, json.dumps(value).encode(), aad)

    def open(self, tenant_id: str, purpose: str, sealed: bytes) -> dict:
        sealed = bytes(sealed)
        if sealed[:1] != VERSION:
            raise VaultError("Unknown secret format.")
        try:
            raw = self._cipher(tenant_id).decrypt(sealed[1:13], sealed[13:], f"{tenant_id}:{purpose}".encode())
        except InvalidTag:
            raise VaultError("The secret cannot be decrypted with this encryption key.") from None
        return json.loads(raw)
