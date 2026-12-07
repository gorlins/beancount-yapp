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

import base64
import os
import socket
import struct
import sys
import threading
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from fava.application import create_app
from plaid import AccountsGetResponse, InstitutionsGetByIdResponse, ItemGetResponse, PlaidError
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

INSTITUTIONS = {
    "access-bank": ("ins_example_1", "First Example Bank", (0x1F, 0x6F, 0xB2)),
    "access-broker": ("ins_example_2", "Example Brokerage", (0x2E, 0x8B, 0x57)),
}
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


def logo(rgb: tuple[int, int, int], size: int = 48) -> str:
    """A made-up institution logo: a plain square PNG, base64-encoded as Plaid sends logos."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\0" + bytes(rgb) * size for _ in range(size))
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
    return base64.b64encode(png).decode()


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
                "item_id": f"ExampleItemId-{access_token}",
                "institution_id": INSTITUTIONS[access_token][0],
                "institution_name": INSTITUTIONS[access_token][1],
                "products": ["transactions"],
                "billed_products": ["transactions"],
                "available_products": ["balance", "investments"],
                "update_type": "background",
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
            "official_name": f"Example {name}",
            "balances": {
                "available": None if type_ == "credit" else balance,
                "current": balance,
                "limit": 5000 if type_ == "credit" else None,
                "iso_currency_code": "USD",
            },
            "holder_category": "personal",
            "persistent_account_id": f"ExamplePersistentId{mask}",
        }
        for name, mask, type_, subtype, balance, account_id in ACCOUNTS[access_token]
    ]
    return construct_type(type_=AccountsGetResponse, object_={"accounts": accounts})


def institutions_get_by_id(institution_id: str, **kwargs: object) -> InstitutionsGetByIdResponse:
    _, name, color = next(i for i in INSTITUTIONS.values() if i[0] == institution_id)
    return construct_type(
        type_=InstitutionsGetByIdResponse,
        object_={
            "institution": {
                "institution_id": institution_id,
                "name": name,
                "url": "https://www.example.com",
                "primary_color": "#{:02x}{:02x}{:02x}".format(*color),
                "logo": logo(color),
                "products": ["transactions", "balance"],
                "country_codes": ["US"],
                "routing_numbers": ["000000000"],
                "oauth": True,
            }
        },
    )


def mock_client() -> PlaidClient:
    api = MagicMock(name="Plaid")
    api.item.get.side_effect = item_get
    api.accounts.get.side_effect = accounts_get
    api.institutions.get_by_id.side_effect = institutions_get_by_id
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
            bank = page.locator('section[data-profile="my-bank"]')
            bank.get_by_role("button", name="Details for Checking ••0000").click()
            bank.locator(".yapp-connection summary").click()
            # Fava's content area scrolls, so make the window tall enough for all of it.
            page.set_viewport_size({"width": 1100, "height": 2000})
            save(page, "plaid-link-details")
            page.set_viewport_size({"width": 1100, "height": 1000})
            bank.get_by_role("button", name="Details for Checking ••0000").click()
            bank.locator(".yapp-connection summary").click()
            page.get_by_text("Link a bank", exact=True).click()
            page.locator("#yapp-save:not([hidden])").wait_for()
            page.locator("#yapp-save input").blur()
            save(page, "plaid-link-save")
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
