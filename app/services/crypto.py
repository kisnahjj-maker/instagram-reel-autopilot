"""Fernet encryption for Meta tokens at rest. Key comes from env only."""
from __future__ import annotations

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


@lru_cache
def _fernet() -> Fernet:
    key = settings.token_encryption_key.encode("utf-8")
    try:
        return Fernet(key)
    except Exception as exc:  # malformed key
        raise RuntimeError(
            "TOKEN_ENCRYPTION_KEY must be a urlsafe-base64 32-byte key "
            '(generate: python -c "from cryptography.fernet import Fernet;'
            "print(Fernet.generate_key().decode())\")"
        ) from exc


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise RuntimeError(
            "Token decryption failed — TOKEN_ENCRYPTION_KEY changed? "
            "Existing Meta connections must be re-authorized."
        ) from exc
