"""Plaid API configuration, read from the environment."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from plaid import Plaid, PlaidEnvironment

from .tokens import DEFAULT_KEYRING_SERVICE

ENV_CLIENT_ID = "PLAID_CLIENT_ID"
ENV_SECRET = "PLAID_SECRET"
ENV_ENVIRONMENT = "PLAID_ENV"
ENV_KEYRING_SERVICE = "PLAID_KEYRING_SERVICE"
ENV_CLIENT_NAME = "PLAID_CLIENT_NAME"
ENV_COUNTRY_CODES = "PLAID_COUNTRY_CODES"
ENV_LANGUAGE = "PLAID_LANGUAGE"

_ENVIRONMENTS = {
    "production": PlaidEnvironment.PRODUCTION,
    "sandbox": PlaidEnvironment.SANDBOX,
}


class ConfigError(RuntimeError):
    """Raised when required Plaid settings are missing or invalid."""


def _load_dotenv(dotenv_path: str | Path | None) -> None:
    """Load a ``.env`` file if python-dotenv is installed."""
    try:
        import dotenv
    except ImportError:
        if dotenv_path is not None:
            raise ConfigError(
                "Loading a .env file requires python-dotenv; install beancount-yapp[dotenv]"
            ) from None
        return
    dotenv.load_dotenv(dotenv_path, override=False)


@dataclass(frozen=True)
class PlaidSettings:
    """Credentials and environment for the Plaid API.

    Attributes:
        client_id: Plaid client id.
        secret: Plaid secret for ``environment``.
        environment: ``"production"`` or ``"sandbox"``.
    """

    client_id: str
    secret: str = field(repr=False)
    environment: str = "production"

    def __post_init__(self) -> None:
        if self.environment.lower() not in _ENVIRONMENTS:
            expected = sorted(_ENVIRONMENTS)
            raise ConfigError(
                f"Unknown Plaid environment {self.environment!r}; expected one of {expected}"
            )

    @property
    def host(self) -> str:
        """The API's base URL for :attr:`environment`."""
        return _ENVIRONMENTS[self.environment.lower()].value

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
        *,
        dotenv_path: str | Path | None = None,
        load_dotenv: bool = True,
    ) -> PlaidSettings:
        """Build settings from environment variables.

        Reads ``PLAID_CLIENT_ID``, ``PLAID_SECRET`` and optionally ``PLAID_ENV``
        (default ``production``). When ``environ`` is not given and
        ``load_dotenv`` is true, a ``.env`` file (``dotenv_path``, or the nearest
        one found by python-dotenv) is loaded first without overriding variables
        that are already set. This needs the optional ``[dotenv]`` extra; without
        it the ``.env`` step is skipped, unless ``dotenv_path`` was given
        explicitly, in which case :class:`ConfigError` is raised.
        """
        if environ is None:
            if load_dotenv:
                _load_dotenv(dotenv_path)
            environ = os.environ

        missing = [k for k in (ENV_CLIENT_ID, ENV_SECRET) if not environ.get(k)]
        if missing:
            raise ConfigError(f"Missing Plaid settings: {', '.join(missing)}")

        return cls(
            client_id=environ[ENV_CLIENT_ID],
            secret=environ[ENV_SECRET],
            environment=environ.get(ENV_ENVIRONMENT, "production"),
        )

    def client(self) -> Plaid:
        """A :class:`plaid.Plaid` client for these settings."""
        return Plaid(
            environment=_ENVIRONMENTS[self.environment.lower()],
            client_id=self.client_id,
            secret=self.secret,
        )


@dataclass(frozen=True)
class ClientOptions:
    """Options for :class:`~beancount_yapp.client.PlaidClient` that aren't credentials.

    Attributes:
        keyring_service: Keyring service holding the access tokens.
        client_name: Name shown to the user in Plaid Link.
        country_codes: Countries whose institutions Plaid Link offers.
        language: Plaid Link's language.
    """

    keyring_service: str = DEFAULT_KEYRING_SERVICE
    client_name: str = "beancount-yapp"
    country_codes: tuple[str, ...] = ("US",)
    language: str = "en"

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
        *,
        dotenv_path: str | Path | None = None,
        load_dotenv: bool = True,
    ) -> ClientOptions:
        """Read options from ``PLAID_KEYRING_SERVICE``, ``PLAID_CLIENT_NAME``,
        ``PLAID_COUNTRY_CODES`` (comma-separated) and ``PLAID_LANGUAGE``.

        Unset variables keep their defaults. A ``.env`` file is loaded first as in
        :meth:`PlaidSettings.from_env`.
        """
        if environ is None:
            if load_dotenv:
                _load_dotenv(dotenv_path)
            environ = os.environ
        defaults = cls()
        countries = environ.get(ENV_COUNTRY_CODES, "")
        return cls(
            keyring_service=environ.get(ENV_KEYRING_SERVICE) or defaults.keyring_service,
            client_name=environ.get(ENV_CLIENT_NAME) or defaults.client_name,
            country_codes=tuple(c.strip() for c in countries.split(",") if c.strip())
            or defaults.country_codes,
            language=environ.get(ENV_LANGUAGE) or defaults.language,
        )
