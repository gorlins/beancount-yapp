"""Fixtures for integration tests against the Plaid sandbox.

The tests in this directory are marked ``plaid_sandbox``. They call the real
Plaid API, in the sandbox environment only, with synthetic sandbox data.
They are deselected by default; run them with::

    PLAID_CLIENT_ID=... PLAID_SECRET=... uv run pytest -m plaid_sandbox

Without credentials they are skipped. A sandbox Item is created once per
session and removed afterwards.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from typing import Any, TypeVar

import plaid
import pytest
from plaid.model.products import Products
from plaid.model.sandbox_public_token_create_request import SandboxPublicTokenCreateRequest

from beancount_yapp.client import PlaidClient, plaid_error_code
from beancount_yapp.config import ENV_CLIENT_ID, ENV_SECRET, PlaidSettings
from beancount_yapp.export import to_plain
from beancount_yapp.tokens import MemoryTokenStore

#: First Platypus Bank: a sandbox institution with transactions and investments.
INSTITUTION_ID = "ins_109508"
PROFILE = "sandbox"
#: How long to wait for the sandbox Item's transactions to be ready.
READY_TIMEOUT = 180.0

T = TypeVar("T")


def retry_not_ready(call: Callable[[], T], timeout: float = READY_TIMEOUT) -> T:
    """Call ``call`` until Plaid stops answering ``PRODUCT_NOT_READY``."""
    deadline = time.monotonic() + timeout
    delay = 1.0
    while True:
        try:
            return call()
        except plaid.ApiException as e:
            if plaid_error_code(e) != "PRODUCT_NOT_READY" or time.monotonic() > deadline:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 15.0)


@pytest.fixture(scope="session")
def sandbox_settings() -> PlaidSettings:
    if not (os.environ.get(ENV_CLIENT_ID) and os.environ.get(ENV_SECRET)):
        pytest.skip(f"Plaid sandbox credentials not set ({ENV_CLIENT_ID}, {ENV_SECRET})")
    # Always the sandbox, whatever PLAID_ENV says: never touch production here.
    return PlaidSettings(os.environ[ENV_CLIENT_ID], os.environ[ENV_SECRET], "sandbox")


@pytest.fixture(scope="session")
def sandbox_client(sandbox_settings: PlaidSettings) -> Iterator[PlaidClient]:
    """A client with a fresh sandbox Item (transactions + investments) under :data:`PROFILE`."""
    client = PlaidClient(settings=sandbox_settings, tokens=MemoryTokenStore())
    response = client.api.sandbox_public_token_create(
        SandboxPublicTokenCreateRequest(
            institution_id=INSTITUTION_ID,
            initial_products=[Products("transactions"), Products("investments")],
        )
    )
    client.exchange_public_token(PROFILE, response["public_token"])
    try:
        wait_for_transactions(client)
        yield client
    finally:
        client.remove_item(PROFILE)


def wait_for_transactions(client: PlaidClient) -> None:
    """Poll ``/transactions/sync`` until the Item's historical pull is complete."""
    deadline = time.monotonic() + READY_TIMEOUT
    delay = 1.0
    while True:
        page: Any = next(client.iter_sync_pages(PROFILE))
        if str(page["transactions_update_status"]) == "HISTORICAL_UPDATE_COMPLETE":
            return
        if time.monotonic() > deadline:
            pytest.fail(f"sandbox transactions not ready: {page['transactions_update_status']}")
        time.sleep(delay)
        delay = min(delay * 2, 15.0)


@pytest.fixture(scope="session")
def sandbox_accounts(sandbox_client: PlaidClient) -> list[dict[str, Any]]:
    accounts: list[dict[str, Any]] = to_plain(sandbox_client.get_accounts(PROFILE))["accounts"]
    return accounts
