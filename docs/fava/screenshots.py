"""Regenerate the Fava extension screenshots in ``images/``.

Run ``make screenshots`` from the repository root. (If Playwright has no browser
yet, first run ``uv run --with playwright playwright install chromium``.)

It serves ``ledgers/example.beancount`` with Fava on a free port, in this
process, with the extension's Plaid client replaced by a mock: the institutions,
accounts and ids below are made up, and nothing calls Plaid or the keyring.
Plaid Link's script is replaced too, by one that "links" a made-up institution
as soon as it opens.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from fava.application import create_app
from plaid import AccountsGetResponse, ItemGetResponse, PlaidError
from plaid.core.unchecked_base_model import construct_type
from plaid.errors import BadRequestError
from playwright.sync_api import Page, sync_playwright
from werkzeug.serving import make_server

from beancount_yapp.client import PlaidClient
from beancount_yapp.fava import PlaidLink
from beancount_yapp.tokens import MemoryTokenStore

HERE = Path(__file__).parent
LEDGER = HERE / "ledgers" / "example.beancount"
IMAGES = HERE / "images"

INSTITUTIONS = {"access-bank": "First Example Bank", "access-broker": "Example Brokerage"}
ACCOUNTS = {
    "access-bank": [
        ("Checking", "0000", "depository", "checking", 2410.17, "ExampleCheckingAccountId0000"),
        ("Savings", "1111", "depository", "savings", 12850.00, "ExampleSavingsAccountId00000"),
        ("Rewards Card", "3333", "credit", "credit card", 412.80, "ExampleCardAccountId00000000"),
    ],
}
# Stands in for https://cdn.plaid.com/link/v2/stable/link-initialize.js.
FAKE_LINK = """
window.Plaid = {create(opts) { return {
  open() { setTimeout(() => opts.onSuccess("public-example", {
    institution: {name: "Example Credit Union"},
    accounts: [{name: "Share Checking", mask: "4444"}, {name: "Share Savings", mask: "5555"}],
  }), 50); },
  destroy() {},
}; }};
"""


def plaid_error(code: str, message: str) -> BadRequestError:
    return BadRequestError(
        body=PlaidError(error_type="ITEM_ERROR", error_code=code, error_message=message)
    )


def item_get(access_token: str) -> ItemGetResponse:
    broken = access_token == "access-broker"
    error = {
        "error_code": "ITEM_LOGIN_REQUIRED",
        "error_message": "the login details of this item have changed",
    }
    return construct_type(
        type_=ItemGetResponse,
        object_={
            "item": {
                "item_id": "item-example",
                "institution_name": INSTITUTIONS[access_token],
                "error": error if broken else None,
            },
            "status": {"transactions": {"last_successful_update": "2026-12-06T14:02:11Z"}},
        },
    )


def accounts_get(access_token: str) -> AccountsGetResponse:
    if access_token not in ACCOUNTS:
        raise plaid_error("ITEM_LOGIN_REQUIRED", "the login details of this item have changed")
    accounts = [
        {
            "account_id": account_id,
            "name": name,
            "mask": mask,
            "type": type_,
            "subtype": subtype,
            "balances": {"current": balance, "iso_currency_code": "USD"},
        }
        for name, mask, type_, subtype, balance, account_id in ACCOUNTS[access_token]
    ]
    return construct_type(type_=AccountsGetResponse, object_={"accounts": accounts})


def mock_client() -> PlaidClient:
    api = MagicMock(name="Plaid")
    api.item.get.side_effect = item_get
    api.accounts.get.side_effect = accounts_get
    api.link.create_token.return_value = SimpleNamespace(link_token="link-sandbox-example")
    tokens = MemoryTokenStore({"my-bank": "access-bank", "my-broker": "access-broker"})
    return PlaidClient(api, tokens=tokens)


def save(page: Page, name: str, margin: int = 24) -> None:
    """Save Fava's content area, down to the end of the page, as ``images/<name>.png``."""
    article = page.locator("article").bounding_box()
    content = page.locator(".yapp-plaid").bounding_box()
    assert article is not None and content is not None
    clip = {
        "x": article["x"],
        "y": article["y"],
        "width": content["x"] + content["width"] - article["x"] + margin,
        "height": content["y"] + content["height"] - article["y"] + margin,
    }
    page.screenshot(path=IMAGES / f"{name}.png", clip=clip, full_page=True, animations="disabled")
    print(f"wrote {IMAGES / name}.png")


def main() -> None:
    os.environ.update(PLAID_CLIENT_ID="example", PLAID_SECRET="example", PLAID_ENV="production")
    app = create_app([LEDGER], load=True)
    extension = app.config["LEDGERS"]["example"].extensions.get_extension("PlaidLink")
    if not isinstance(extension, PlaidLink):
        sys.exit("The example ledger doesn't load the PlaidLink extension")
    extension.client = mock_client()

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = make_server("127.0.0.1", port, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(
                viewport={"width": 1100, "height": 1000}, device_scale_factor=2, locale="en-US"
            )
            page.route(
                "https://cdn.plaid.com/**",
                lambda route: route.fulfill(content_type="text/javascript", body=FAKE_LINK),
            )
            page.goto(f"http://127.0.0.1:{port}/example/extension/PlaidLink/")
            page.locator('section[data-profile="my-bank"] table').wait_for()
            page.locator('section[data-profile="my-broker"] .yapp-error').wait_for()
            save(page, "plaid-link")
            page.get_by_text("Link a bank", exact=True).click()
            page.locator("#yapp-save:not([hidden])").wait_for()
            page.locator("#yapp-save input").blur()
            save(page, "plaid-link-save")
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
