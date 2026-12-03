"""Utilities for downloading account and transaction data from Plaid.

Typical use::

    from beancount_yapp.plaid import PlaidClient

    client = PlaidClient()  # credentials from PLAID_CLIENT_ID / PLAID_SECRET / PLAID_ENV
    result = client.sync_transactions("my-bank", cursor=saved_cursor)
"""

from .client import PlaidClient, SyncResult, plaid_error_code
from .config import ConfigError, PlaidSettings
from .tokens import (
    KeyringTokenStore,
    MemoryTokenStore,
    TokenNotFoundError,
    TokenStore,
)

__all__ = [
    "ConfigError",
    "KeyringTokenStore",
    "MemoryTokenStore",
    "PlaidClient",
    "PlaidSettings",
    "SyncResult",
    "TokenNotFoundError",
    "TokenStore",
    "plaid_error_code",
]
