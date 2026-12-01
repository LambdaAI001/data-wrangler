"""Encrypting connection credentials at rest."""

from collections.abc import Sequence

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from pydantic import SecretStr

from app.core.errors import ServiceUnavailableError


class SecretsNotConfiguredError(ServiceUnavailableError):
    code = "secrets_not_configured"


class SecretBox:
    """Fernet encryption (AES-128-CBC with HMAC-SHA256) with key rotation.

    The first key encrypts; every key can decrypt. To rotate, put a new key first, keep
    the old ones until every stored secret has been re-saved, then drop them.
    """

    def __init__(self, keys: Sequence[SecretStr]) -> None:
        if not keys:
            raise SecretsNotConfiguredError(
                "Database connections are not available: no encryption key is configured."
            )
        self._fernet = MultiFernet([Fernet(k.get_secret_value().encode()) for k in keys])

    def encrypt(self, plaintext: str) -> bytes:
        return self._fernet.encrypt(plaintext.encode())

    def decrypt(self, token: bytes) -> str:
        try:
            return self._fernet.decrypt(token).decode()
        except InvalidToken as exc:
            # Wrong or removed key: never say more than that.
            raise SecretsNotConfiguredError("A stored credential could not be decrypted.") from exc


def generate_key() -> str:
    """A new key for BELLA_SECRETS_KEYS."""
    return Fernet.generate_key().decode()
