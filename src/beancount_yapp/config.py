"""Plaid API configuration, read from the environment."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import plaid

ENV_CLIENT_ID = "PLAID_CLIENT_ID"
ENV_SECRET = "PLAID_SECRET"
ENV_ENVIRONMENT = "PLAID_ENV"

_HOSTS = {
    "production": plaid.Environment.Production,
    "sandbox": plaid.Environment.Sandbox,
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
        if self.environment.lower() not in _HOSTS:
            raise ConfigError(
                f"Unknown Plaid environment {self.environment!r}; expected one of {sorted(_HOSTS)}"
            )

    @property
    def host(self) -> str:
        return str(_HOSTS[self.environment.lower()])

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

    def to_configuration(self) -> plaid.Configuration:
        """Return a ``plaid.Configuration`` for these settings."""
        return plaid.Configuration(
            host=self.host,
            api_key={"clientId": self.client_id, "secret": self.secret},
        )
