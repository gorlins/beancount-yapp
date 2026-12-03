"""Storage for Plaid access tokens, keyed by a user-chosen profile name.

A *profile* names one Plaid Item (one linked login at one institution), e.g.
``"chase"`` or ``"vanguard-ira"``.
"""

from __future__ import annotations

from typing import Protocol

import keyring
import keyring.errors

DEFAULT_KEYRING_SERVICE = "plaid"


class TokenNotFoundError(LookupError):
    """Raised when no access token is stored for a profile."""

    def __init__(self, profile: str) -> None:
        super().__init__(f"No Plaid access token stored for profile {profile!r}")
        self.profile = profile


class TokenStore(Protocol):
    """Where Plaid access tokens are kept."""

    def get(self, profile: str) -> str | None: ...

    def set(self, profile: str, access_token: str) -> None: ...

    def delete(self, profile: str) -> None: ...


def require_token(store: TokenStore, profile: str) -> str:
    """Return the token for ``profile`` or raise :class:`TokenNotFoundError`."""
    token = store.get(profile)
    if not token:
        raise TokenNotFoundError(profile)
    return token


class KeyringTokenStore:
    """Stores tokens in the system keyring (macOS Keychain, Secret Service, ...)."""

    def __init__(self, service: str = DEFAULT_KEYRING_SERVICE) -> None:
        self.service = service

    def get(self, profile: str) -> str | None:
        return keyring.get_password(self.service, profile)

    def set(self, profile: str, access_token: str) -> None:
        keyring.set_password(self.service, profile, access_token)

    def delete(self, profile: str) -> None:
        try:
            keyring.delete_password(self.service, profile)
        except keyring.errors.PasswordDeleteError as e:
            raise TokenNotFoundError(profile) from e


class MemoryTokenStore:
    """In-memory token store, useful for tests and scripting."""

    def __init__(self, tokens: dict[str, str] | None = None) -> None:
        self.tokens: dict[str, str] = dict(tokens or {})

    def get(self, profile: str) -> str | None:
        return self.tokens.get(profile)

    def set(self, profile: str, access_token: str) -> None:
        self.tokens[profile] = access_token

    def delete(self, profile: str) -> None:
        try:
            del self.tokens[profile]
        except KeyError as e:
            raise TokenNotFoundError(profile) from e
