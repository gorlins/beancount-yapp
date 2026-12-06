"""The PlaidLink Fava extension against the Plaid sandbox.

Plaid Link itself runs in a browser, so the public token it would hand to the
page comes from ``/sandbox/public_token/create`` instead. See ``conftest.py``
for how to run these tests.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fava.application import create_app
from flask.testing import FlaskClient
from plaid.model.products import Products
from plaid.model.sandbox_item_reset_login_request import SandboxItemResetLoginRequest
from plaid.model.sandbox_public_token_create_request import SandboxPublicTokenCreateRequest

from beancount_yapp.client import PlaidClient
from beancount_yapp.config import PlaidSettings
from beancount_yapp.fava import PlaidLink
from beancount_yapp.tokens import MemoryTokenStore, TokenNotFoundError

from .conftest import INSTITUTION_ID

pytestmark = pytest.mark.plaid_sandbox

BASE = "/sandbox/extension/PlaidLink"
PROFILE = "fava-sandbox"
LEDGER = """\
option "title" "Sandbox"
2026-01-01 custom "fava-extension" "beancount_yapp.fava"
"""


@pytest.fixture
def plaid_client(sandbox_settings: PlaidSettings) -> Iterator[PlaidClient]:
    client = PlaidClient(settings=sandbox_settings, tokens=MemoryTokenStore())
    yield client
    with contextlib.suppress(TokenNotFoundError):  # if a test failed before removing it
        client.remove_item(PROFILE)


@pytest.fixture
def web(tmp_path: Path, plaid_client: PlaidClient) -> FlaskClient:
    ledger = tmp_path / "ledger.beancount"
    ledger.write_text(LEDGER)
    app = create_app([ledger], load=True)
    ext = app.config["LEDGERS"]["sandbox"].extensions.get_extension("PlaidLink")
    assert isinstance(ext, PlaidLink)
    ext.client = plaid_client
    return app.test_client()


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.json
    return response.json


def test_link_update_and_remove(web: FlaskClient, plaid_client: PlaidClient) -> None:
    token = ok(web.post(f"{BASE}/link_token", json={"products": ["transactions"]}))
    assert token["link_token"].startswith("link-sandbox-")

    # What Plaid Link would return to the page after the user logs in.
    public_token = plaid_client.api.sandbox_public_token_create(
        SandboxPublicTokenCreateRequest(
            institution_id=INSTITUTION_ID, initial_products=[Products("transactions")]
        )
    )["public_token"]
    item = ok(web.post(f"{BASE}/exchange", json={"profile": PROFILE, "public_token": public_token}))
    assert item["linked"] is True
    assert item["error"] is None
    assert item["item"]["institution_id"] == INSTITUTION_ID
    assert item["item"]["institution_name"]
    assert item["accounts"]
    assert all(a["account_id"] for a in item["accounts"])

    assert PROFILE in ok(web.get(f"{BASE}/profiles"))["profiles"]
    again = web.post(f"{BASE}/exchange", json={"profile": PROFILE, "public_token": public_token})
    assert again.status_code == 409

    # A broken login is reported, and update mode can fix it.
    plaid_client.api.sandbox_item_reset_login(
        SandboxItemResetLoginRequest(access_token=plaid_client.tokens.get(PROFILE))
    )
    item = ok(web.get(f"{BASE}/item", query_string={"profile": PROFILE}))
    assert item["needs_update"] is True
    update = ok(
        web.post(f"{BASE}/link_token", json={"update_profile": PROFILE, "account_selection": True})
    )
    assert update["link_token"].startswith("link-sandbox-")

    assert ok(web.post(f"{BASE}/remove", json={"profile": PROFILE})) == {"removed": PROFILE}
    assert plaid_client.tokens.get(PROFILE) is None
