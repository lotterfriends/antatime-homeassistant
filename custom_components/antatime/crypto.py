"""Ende-zu-Ende-Verschlüsselung des Syncs.

Gegenstück zu lib/sync/sync_crypto.dart der App und src/crypto.ts des Widgets:
Aus dem Sync-Code werden per HKDF-SHA256 die Vault-ID (16 Byte), der
AES-256-GCM-Schlüssel und der HMAC-Schlüssel für die Datensatz-Namen abgeleitet.
"""

import hashlib
import hmac
import os
from typing import NamedTuple

from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_SALT = b"antatime-sync-v1"
_AUTH_SALT = b"antatime-auth-v1"
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_CODE_LENGTH = 25
_SERVER_KEY_LENGTH = 52
_NONCE_LENGTH = 12
_TAG_LENGTH = 16

# Was die Verschlüsselung einem Datensatz hinzufügt.
OVERHEAD = _NONCE_LENGTH + _TAG_LENGTH


def _hkdf(secret: bytes, salt: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=SHA256(), length=32, salt=salt, info=info).derive(secret)


def _normalize(value: str, length: int) -> str | None:
    text = "".join(c for c in value.upper() if not c.isspace() and c not in "-_.")
    text = text.replace("O", "0").replace("I", "1").replace("L", "1")
    if len(text) != length or any(c not in _ALPHABET for c in text):
        return None
    return text


def normalize_code(value: str) -> str | None:
    """Sync-Code normalisieren wie die App; `None`, wenn er ungültig ist."""
    return _normalize(value, _CODE_LENGTH)


def decode_server_key(value: str) -> bytes | None:
    """Server-Schlüssel lesen (52 Zeichen Base32, 32 Byte)."""
    if (text := _normalize(value, _SERVER_KEY_LENGTH)) is None:
        return None
    number = 0
    for char in text:
        number = number << 5 | _ALPHABET.index(char)
    # 52 Zeichen sind 260 Bit; die vier überzähligen müssen 0 sein.
    return None if number & 0xF else (number >> 4).to_bytes(32)


class SyncCrypto:
    """Aus dem Sync-Code abgeleitete Schlüssel."""

    def __init__(self, code: str) -> None:
        """Schlüssel aus dem normalisierten Sync-Code ableiten."""
        secret = code.encode()
        self.vault_id = _hkdf(secret, _SALT, b"vault")[:16]
        self._aes = AESGCM(_hkdf(secret, _SALT, b"enc"))
        self._mac = _hkdf(secret, _SALT, b"mac")

    @property
    def fingerprint(self) -> str:
        """Kennung des Sync-Codes, aus der sich nichts ableiten lässt."""
        return hashlib.sha256(b"antatime-homeassistant" + self.vault_id).hexdigest()

    def record_key(self, name: str) -> bytes:
        """Schlüssel eines Datensatzes auf dem Server (16 Byte)."""
        return hmac.digest(self._mac, name.encode(), "sha256")[:16]

    def encrypt(self, plain: bytes, aad: bytes) -> bytes:
        """Ergebnis: Nonce ‖ Chiffretext ‖ Tag."""
        nonce = os.urandom(_NONCE_LENGTH)
        return nonce + self._aes.encrypt(nonce, plain, aad)

    def decrypt(self, data: bytes, aad: bytes) -> bytes:
        """Entschlüsseln; wirft bei manipulierten Daten `InvalidTag`."""
        if len(data) < OVERHEAD:
            raise ValueError("Datensatz zu kurz")
        return self._aes.decrypt(data[:_NONCE_LENGTH], data[_NONCE_LENGTH:], aad)


class ChallengeAnswer(NamedTuple):
    """Felder für AUTH und der Nachweis, den der Server liefern muss."""

    eph_pub: bytes
    mac: bytes
    proof: bytes


def answer_challenge(server_key: bytes, nonce: bytes) -> ChallengeAnswer:
    """CHALLENGE des Servers beantworten (siehe antatime-server/src/auth.ts)."""
    private = X25519PrivateKey.generate()
    eph_pub = private.public_key().public_bytes_raw()
    shared = private.exchange(X25519PublicKey.from_public_bytes(server_key))
    key = _hkdf(shared, _AUTH_SALT, nonce + eph_pub + server_key)
    return ChallengeAnswer(
        eph_pub,
        hmac.digest(key, b"client" + nonce, "sha256"),
        hmac.digest(key, b"server" + nonce, "sha256"),
    )
