import datetime
import json
from unittest.mock import MagicMock

import plaid
import pytest

from beancount_yapp.client import PlaidClient
from beancount_yapp.tokens import MemoryTokenStore, TokenNotFoundError

START = datetime.date(2026, 1, 1)
END = datetime.date(2026, 1, 31)


def api_error(code: str) -> plaid.ApiException:
    e = plaid.ApiException(status=400, reason="Bad Request")
    e.body = json.dumps({"error_code": code})
    return e


def sync_page(added: list[str], cursor: str, has_more: bool) -> dict[str, object]:
    return {
        "added": added,
        "modified": [],
        "removed": [],
        "accounts": ["acct"],
        "next_cursor": cursor,
        "has_more": has_more,
    }


def test_missing_token(client: PlaidClient) -> None:
    with pytest.raises(TokenNotFoundError):
        client.get_accounts("nope")


def test_get_accounts(client: PlaidClient, api: MagicMock) -> None:
    client.get_accounts("bank")
    (req,), _ = api.accounts_get.call_args
    assert req.access_token == "access-sandbox-123"


def test_sync_accumulates_pages(client: PlaidClient, api: MagicMock) -> None:
    api.transactions_sync.side_effect = [
        sync_page(["t1"], "c1", True),
        sync_page(["t2"], "c2", False),
    ]
    result = client.sync_transactions("bank", cursor="c0")
    assert result.added == ["t1", "t2"]
    assert result.next_cursor == "c2"
    assert result.accounts == ["acct"]
    cursors = [c.args[0].cursor for c in api.transactions_sync.call_args_list]
    assert cursors == ["c0", "c1"]


def test_sync_restarts_on_mutation(client: PlaidClient, api: MagicMock) -> None:
    api.transactions_sync.side_effect = [
        sync_page(["t1"], "c1", True),
        api_error("TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION"),
        sync_page(["t1"], "c1", True),
        sync_page(["t2"], "c2", False),
    ]
    result = client.sync_transactions("bank")
    assert result.added == ["t1", "t2"]
    cursors = [c.args[0].cursor for c in api.transactions_sync.call_args_list]
    assert cursors == ["", "c1", "", "c1"]


def test_sync_other_errors_propagate(client: PlaidClient, api: MagicMock) -> None:
    api.transactions_sync.side_effect = api_error("ITEM_LOGIN_REQUIRED")
    with pytest.raises(plaid.ApiException):
        client.sync_transactions("bank")


def test_get_transactions_paginates(client: PlaidClient, api: MagicMock) -> None:
    api.transactions_get.side_effect = [
        {"transactions": ["a", "b"], "total_transactions": 3, "accounts": []},
        {"transactions": ["c"], "total_transactions": 3, "accounts": ["acct"]},
    ]
    response = client.get_transactions("bank", START, END, account_ids=["x"])
    assert response["transactions"] == ["a", "b", "c"]
    assert response["accounts"] == ["acct"]
    reqs = [c.args[0] for c in api.transactions_get.call_args_list]
    assert [r.options.offset for r in reqs] == [0, 2]
    assert reqs[0].options.account_ids == ["x"]
    assert reqs[0].start_date == START


def test_get_transactions_stops_on_empty_page(client: PlaidClient, api: MagicMock) -> None:
    api.transactions_get.return_value = {"transactions": [], "total_transactions": 5}
    assert client.get_transactions("bank", START, END)["transactions"] == []
    assert api.transactions_get.call_count == 1


def test_get_investment_transactions(client: PlaidClient, api: MagicMock) -> None:
    api.investments_transactions_get.return_value = {
        "investment_transactions": ["i1"],
        "total_investment_transactions": 1,
        "securities": ["s"],
    }
    response = client.get_investment_transactions("bank", START, END)
    assert response["investment_transactions"] == ["i1"]
    assert response["securities"] == ["s"]


def test_create_link_token_new_item(client: PlaidClient, api: MagicMock) -> None:
    api.link_token_create.return_value = {"link_token": "link-123"}
    assert client.create_link_token(["investments"]) == "link-123"
    (req,), _ = api.link_token_create.call_args
    assert [str(p) for p in req.products] == ["investments"]
    assert "access_token" not in req


def test_create_link_token_update_mode(client: PlaidClient, api: MagicMock) -> None:
    api.link_token_create.return_value = {"link_token": "link-456"}
    client.create_link_token(update_profile="bank")
    (req,), _ = api.link_token_create.call_args
    assert req.access_token == "access-sandbox-123"
    assert "products" not in req


def test_exchange_public_token_stores(
    client: PlaidClient, api: MagicMock, tokens: MemoryTokenStore
) -> None:
    api.item_public_token_exchange.return_value = {"access_token": "access-new"}
    assert client.exchange_public_token("broker", "public-xyz") == "access-new"
    assert tokens.get("broker") == "access-new"


def test_remove_item_forgets_token(
    client: PlaidClient, api: MagicMock, tokens: MemoryTokenStore
) -> None:
    client.remove_item("bank")
    api.item_remove.assert_called_once()
    assert tokens.get("bank") is None


def test_sync_pages_returns_raw_pages(client: PlaidClient, api: MagicMock) -> None:
    api.transactions_sync.side_effect = [
        sync_page(["t1"], "c1", True),
        api_error("TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION"),
        sync_page(["t1"], "c1", True),
        sync_page(["t2"], "c2", False),
    ]
    pages = client.sync_pages("bank", "c0", account_id="acct")
    assert [p["next_cursor"] for p in pages] == ["c1", "c2"]
    assert api.transactions_sync.call_args.args[0].options.account_id == "acct"


def test_iter_transaction_pages(client: PlaidClient, api: MagicMock) -> None:
    api.transactions_get.side_effect = [
        {"transactions": ["a", "b"], "total_transactions": 3},
        {"transactions": ["c"], "total_transactions": 3},
    ]
    pages = list(client.iter_transaction_pages("bank", START, END, ["x"]))
    assert [p["transactions"] for p in pages] == [["a", "b"], ["c"]]


def test_get_item(client: PlaidClient, api: MagicMock) -> None:
    client.get_item("bank")
    (req,), _ = api.item_get.call_args
    assert req.access_token == "access-sandbox-123"


def test_create_link_token_account_selection(client: PlaidClient, api: MagicMock) -> None:
    api.link_token_create.return_value = {"link_token": "link-789"}
    client.create_link_token(update_profile="bank", account_selection=True)
    (req,), _ = api.link_token_create.call_args
    assert req.access_token == "access-sandbox-123"
    assert req.update.account_selection_enabled is True
