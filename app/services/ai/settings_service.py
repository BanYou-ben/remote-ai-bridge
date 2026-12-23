"""Application service boundary for the local AI settings."""
from __future__ import annotations

from pathlib import Path

from app.infrastructure.ai.key_store import DeepSeekKeyStore, CredentialStoreError, valid_api_key


class AISettingsError(RuntimeError):
    """Protected credential storage is inaccessible."""


class AISettingsService:
    def __init__(self, state_dir: Path):
        try:
            self._store = DeepSeekKeyStore(state_dir)
        except (CredentialStoreError, OSError):
            raise AISettingsError("protected credential storage unavailable") from None

    def configured(self) -> bool:
        try:
            return self._store.configured()
        except (CredentialStoreError, OSError):
            return False

    def load(self) -> str | None:
        try:
            return self._store.load()
        except (CredentialStoreError, OSError):
            raise AISettingsError("protected credential storage unavailable") from None

    def save(self, value: str) -> None:
        try:
            self._store.save(value)
        except (CredentialStoreError, OSError):
            raise AISettingsError("protected credential storage unavailable") from None

    def clear(self) -> None:
        try:
            self._store.clear()
        except (CredentialStoreError, OSError):
            raise AISettingsError("protected credential storage unavailable") from None
