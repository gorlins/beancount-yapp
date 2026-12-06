"""Storage for Plaid access tokens, keyed by a user-chosen profile name.

A *profile* names one Plaid Item (one linked login at one institution), e.g.
``"chase"`` or ``"vanguard-ira"``.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Protocol

import keyring
import keyring.errors

DEFAULT_KEYRING_SERVICE = "plaid"
#: Keyring entry (in the same service) listing the stored profiles, since
#: keyrings can't enumerate their entries.
PROFILE_INDEX = "__yapp_profiles__"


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

    def profiles(self) -> list[str]:
        """Names of the profiles with a stored token, sorted."""
        ...


def require_token(store: TokenStore, profile: str) -> str:
    """Return the token for ``profile`` or raise :class:`TokenNotFoundError`."""
    token = store.get(profile)
    if not token:
        raise TokenNotFoundError(profile)
    return token


class KeyringTokenStore:
    """Stores tokens in the system keyring (macOS Keychain, Secret Service, ...).

    Each profile is one entry of ``service``. Because keyrings can't list their
    entries, the profile names are also kept in an index entry,
    :data:`PROFILE_INDEX`; tokens stored before the index existed are not listed
    by :meth:`profiles` until they are set again.
    """

    def __init__(self, service: str = DEFAULT_KEYRING_SERVICE) -> None:
        self.service = service

    def get(self, profile: str) -> str | None:
        if profile == PROFILE_INDEX:
            return None
        return keyring.get_password(self.service, profile)

    def set(self, profile: str, access_token: str) -> None:
        if profile == PROFILE_INDEX:
            raise ValueError(f"{PROFILE_INDEX!r} is reserved and can't be a profile name")
        keyring.set_password(self.service, profile, access_token)
        self._write_index([*self._read_index(), profile])

    def delete(self, profile: str) -> None:
        if profile == PROFILE_INDEX:
            raise TokenNotFoundError(profile)
        try:
            keyring.delete_password(self.service, profile)
        except keyring.errors.PasswordDeleteError as e:
            raise TokenNotFoundError(profile) from e
        finally:
            self._write_index(n for n in self._read_index() if n != profile)

    def profiles(self) -> list[str]:
        return self._read_index()

    def _read_index(self) -> list[str]:
        raw = keyring.get_password(self.service, PROFILE_INDEX)
        try:
            names = json.loads(raw) if raw else []
        except ValueError:
            return []
        return sorted(str(n) for n in names) if isinstance(names, list) else []

    def _write_index(self, names: Iterable[str]) -> None:
        new = sorted(frozenset(names))
        if new != self._read_index():
            keyring.set_password(self.service, PROFILE_INDEX, json.dumps(new))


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

    def profiles(self) -> list[str]:
        return sorted(self.tokens)
