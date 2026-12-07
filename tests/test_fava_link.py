"""Tests for the PlaidLink Fava extension, through Fava's Flask app with a mocked Plaid API."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fava.application import create_app
from flask import Flask
from flask.testing import FlaskClient
from plaid import AccountsGetResponse, InstitutionsGetByIdResponse, ItemGetResponse
from plaid.core.unchecked_base_model import construct_type

from beancount_yapp.client import PlaidClient
from beancount_yapp.fava import PlaidLink
from beancount_yapp.fava.link import LinkSettings
from beancount_yapp.tokens import MemoryTokenStore

from .conftest import api_error

BASE = "/test/extension/PlaidLink"

LEDGER = """\
option "title" "Test"
2026-01-01 custom "fava-extension" "beancount_yapp.fava" "{CONFIG}"
"""

ITEM = {
    "item": {
        "item_id": "item-1",
        "institution_id": "ins_1",
        "institution_name": "Example Bank",
        "products": ["transactions"],
        "error": None,
    },
    "status": {"transactions": {"last_successful_update": "2026-01-31T12:00:00Z"}},
}
ACCOUNTS = {
    "accounts": [
        {
            "account_id": "acct-1",
            "name": "Checking",
            "mask": "0000",
            "type": "depository",
            "subtype": "checking",
            "balances": {"current": 100.5, "iso_currency_code": "USD"},
            "persistent_account_id": "persistent-1",
            "holder_category": "personal",
        }
    ]
}


INSTITUTION = {
    "institution": {
        "institution_id": "ins_1",
        "name": "Example Bank",
        "url": "https://bank.example",
        "logo": "iVBORw0KGgo=",
        "oauth": False,
    }
}


def item_response(item: dict[str, Any], status: Any = None) -> ItemGetResponse:
    return construct_type(type_=ItemGetResponse, object_={"item": item, "status": status})


def make_app(tmp_path: Path, config: str = "{'profiles': ['listed']}") -> Flask:
    ledger = tmp_path / "ledger.beancount"
    ledger.write_text(LEDGER.replace("{CONFIG}", config))
    app = create_app([ledger], load=True)
    app.testing = True
    return app


def extension(app: Flask) -> PlaidLink:
    ext = app.config["LEDGERS"]["test"].extensions.get_extension("PlaidLink")
    assert isinstance(ext, PlaidLink)
    return ext


@pytest.fixture
def api() -> MagicMock:
    api = MagicMock(name="Plaid")
    api.item.get.return_value = construct_type(type_=ItemGetResponse, object_=ITEM)
    api.accounts.get.return_value = construct_type(type_=AccountsGetResponse, object_=ACCOUNTS)
    api.institutions.get_by_id.return_value = construct_type(
        type_=InstitutionsGetByIdResponse, object_=INSTITUTION
    )
    api.link.create_token.return_value = SimpleNamespace(link_token="link-1")
    api.item.exchange_public_token.return_value = SimpleNamespace(access_token="access-new")
    return api


@pytest.fixture
def tokens() -> MemoryTokenStore:
    return MemoryTokenStore({"bank": "access-1"})


@pytest.fixture
def app(
    tmp_path: Path, api: MagicMock, tokens: MemoryTokenStore, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Flask]:
    monkeypatch.setenv("PLAID_CLIENT_ID", "id")
    monkeypatch.setenv("PLAID_SECRET", "secret")
    monkeypatch.setenv("PLAID_ENV", "sandbox")
    app = make_app(tmp_path)
    extension(app).client = PlaidClient(api, tokens=tokens)
    yield app


@pytest.fixture
def web(app: Flask) -> FlaskClient:
    return app.test_client()


def post(web: FlaskClient, endpoint: str, body: Any) -> Any:
    return web.post(f"{BASE}/{endpoint}", json=body)


def test_report_page_and_js_module(web: FlaskClient) -> None:
    page = web.get(f"{BASE}/")
    assert page.status_code == 200
    assert b'data-yapp-link="investments"' in page.data
    js = web.get("/test/extension_js_module/PlaidLink.js")
    assert js.status_code == 200
    assert b"onExtensionPageLoad" in js.data


def test_profiles_merges_keyring_and_config(web: FlaskClient) -> None:
    res = web.get(f"{BASE}/profiles")
    assert res.json == {
        "profiles": ["bank", "listed"],
        "environment": "sandbox",
        "config_error": None,
    }


def test_profiles_reports_missing_credentials(
    web: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PLAID_SECRET")
    res = web.get(f"{BASE}/profiles")
    assert res.status_code == 200
    assert res.json is not None
    assert "PLAID_SECRET" in res.json["config_error"]
    assert res.json["profiles"] == ["listed"]


def test_item_summary(web: FlaskClient) -> None:
    res = web.get(f"{BASE}/item", query_string={"profile": "bank"})
    assert res.status_code == 200
    data = res.json
    assert data is not None
    assert data["linked"] is True
    assert data["item"]["institution_name"] == "Example Bank"
    assert data["error"] is None
    assert data["needs_update"] is False
    assert data["status"] == ITEM["status"]
    assert data["institution"] == INSTITUTION["institution"]
    # Every field Plaid set, for the details view.
    assert data["accounts"] == ACCOUNTS["accounts"]


def test_item_without_institution(web: FlaskClient, api: MagicMock) -> None:
    api.institutions.get_by_id.side_effect = api_error("INVALID_INSTITUTION")
    data = web.get(f"{BASE}/item", query_string={"profile": "bank"}).json
    assert data is not None
    assert data["institution"] is None
    assert data["error"] is None
    assert data["accounts"] == ACCOUNTS["accounts"]


def test_item_needing_update(web: FlaskClient, api: MagicMock) -> None:
    api.item.get.return_value = item_response(
        {**ITEM["item"], "error": {"error_code": "ITEM_LOGIN_REQUIRED"}}
    )
    api.accounts.get.side_effect = api_error("ITEM_LOGIN_REQUIRED")
    data = web.get(f"{BASE}/item", query_string={"profile": "bank"}).json
    assert data is not None
    assert data["linked"] is True
    assert data["needs_update"] is True
    assert data["accounts"] == []


def test_item_plaid_error(web: FlaskClient, api: MagicMock) -> None:
    api.item.get.side_effect = api_error("INVALID_ACCESS_TOKEN", "bad token")
    data = web.get(f"{BASE}/item", query_string={"profile": "bank"}).json
    assert data is not None
    assert data["linked"] is False
    assert data["error"]["error_message"] == "bad token"
    assert data["needs_update"] is False


def test_item_without_token(web: FlaskClient, api: MagicMock) -> None:
    data = web.get(f"{BASE}/item", query_string={"profile": "listed"}).json
    assert data is not None
    assert data["linked"] is False
    assert "No access token" in data["error"]["error_message"]
    api.item.get.assert_not_called()


def test_item_needs_profile(web: FlaskClient) -> None:
    res = web.get(f"{BASE}/item")
    assert res.status_code == 400
    assert res.json is not None
    assert res.json["detail"] == "Missing 'profile'."


def test_link_token_new(web: FlaskClient, api: MagicMock) -> None:
    res = post(web, "link_token", {"products": ["investments"]})
    assert res.json == {"link_token": "link-1"}
    assert api.link.create_token.call_args.kwargs["products"] == ["investments"]


def test_link_token_bad_product(web: FlaskClient) -> None:
    res = post(web, "link_token", {"products": ["nonsense"]})
    assert res.status_code == 400
    assert res.json is not None
    assert "Unknown Plaid product" in res.json["detail"]


def test_link_token_update(web: FlaskClient, api: MagicMock) -> None:
    post(web, "link_token", {"update_profile": "bank", "account_selection": True})
    call = api.link.create_token.call_args.kwargs
    assert call["access_token"] == "access-1"
    assert call["update"] == {"account_selection_enabled": True}


def test_link_token_update_unknown_profile(web: FlaskClient) -> None:
    res = post(web, "link_token", {"update_profile": "nope"})
    assert res.status_code == 404


def test_link_token_plaid_error(web: FlaskClient, api: MagicMock) -> None:
    api.link.create_token.side_effect = api_error("INVALID_FIELD", "bad field")
    res = post(web, "link_token", {})
    assert res.status_code == 502
    assert res.json is not None
    assert res.json["detail"] == "Plaid: bad field"
    assert res.json["plaid_error"]["error_code"] == "INVALID_FIELD"


def test_post_needs_json(web: FlaskClient) -> None:
    res = web.post(f"{BASE}/link_token", data="products=transactions")
    assert res.status_code == 400


def test_exchange_stores_token(web: FlaskClient, api: MagicMock, tokens: MemoryTokenStore) -> None:
    res = post(web, "exchange", {"profile": "new-bank", "public_token": "public-1"})
    assert res.status_code == 200
    assert tokens.get("new-bank") == "access-new"
    api.item.exchange_public_token.assert_called_once_with(public_token="public-1")
    assert res.json is not None
    assert res.json["profile"] == "new-bank"
    assert res.json["linked"] is True


def test_exchange_refuses_existing_profile(
    web: FlaskClient, api: MagicMock, tokens: MemoryTokenStore
) -> None:
    res = post(web, "exchange", {"profile": "bank", "public_token": "public-1"})
    assert res.status_code == 409
    assert tokens.get("bank") == "access-1"
    api.item.exchange_public_token.assert_not_called()


@pytest.mark.parametrize("profile", ["", "-x", "has space", "a/b", "__yapp_profiles__", 3])
def test_exchange_validates_profile(web: FlaskClient, profile: object) -> None:
    res = post(web, "exchange", {"profile": profile, "public_token": "public-1"})
    assert res.status_code == 400


def test_exchange_needs_public_token(web: FlaskClient) -> None:
    assert post(web, "exchange", {"profile": "x"}).status_code == 400


def test_remove(web: FlaskClient, api: MagicMock, tokens: MemoryTokenStore) -> None:
    res = post(web, "remove", {"profile": "bank"})
    assert res.json == {"removed": "bank"}
    api.item.remove.assert_called_once()
    assert tokens.get("bank") is None


def test_remove_unknown(web: FlaskClient, api: MagicMock) -> None:
    assert post(web, "remove", {"profile": "listed"}).status_code == 404
    api.item.remove.assert_not_called()


def test_get_not_allowed_for_changes(web: FlaskClient) -> None:
    assert web.get(f"{BASE}/exchange").status_code == 404


def test_settings_from_config() -> None:
    assert LinkSettings.from_config({"profiles": ["a"]}).profiles == ("a",)
    assert LinkSettings.from_config(None) == LinkSettings()


@pytest.mark.parametrize(
    "config", [[], {"nope": 1}, {"dotenv": ".env"}, {"profiles": "a"}, {"profiles": [1]}]
)
def test_settings_reject_bad_config(config: object) -> None:
    with pytest.raises(ValueError):
        LinkSettings.from_config(config)


def test_bad_config_is_a_ledger_error(tmp_path: Path) -> None:
    app = make_app(tmp_path, "{'nope': 1}")
    ledger = app.config["LEDGERS"]["test"]
    assert ledger.extensions.get_extension("PlaidLink") is None
    assert any("nope" in str(e.message) for e in ledger.extensions.errors)


def test_client_from_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLAID_KEYRING_SERVICE", "svc")
    monkeypatch.setenv("PLAID_CLIENT_NAME", "Me")
    client = extension(make_app(tmp_path)).client
    assert client.client_name == "Me"
    assert client.tokens.service == "svc"  # type: ignore[attr-defined]
