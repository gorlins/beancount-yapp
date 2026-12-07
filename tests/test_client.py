import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from plaid import InvestmentsTransactionsGetResponse, TransactionsGetResponse
from plaid.core.api_error import ApiError

from beancount_yapp.client import PlaidClient, plaid_error_code
from beancount_yapp.tokens import MemoryTokenStore, TokenNotFoundError

from .conftest import api_error, pager

START = datetime.date(2026, 1, 1)
END = datetime.date(2026, 1, 31)


def sync_page(added: list[str], cursor: str, has_more: bool) -> SimpleNamespace:
    return SimpleNamespace(
        added=added,
        modified=[],
        removed=[],
        accounts=["acct"],
        next_cursor=cursor,
        has_more=has_more,
    )


def get_page(ids: list[str], total: int, **fields: Any) -> TransactionsGetResponse:
    return TransactionsGetResponse.model_construct(
        transactions=[{"transaction_id": i} for i in ids], total_transactions=total, **fields
    )


def ids(items: list[Any], field: str = "transaction_id") -> list[str]:
    return [getattr(i, field) for i in items]


def kwargs(mock: MagicMock) -> list[dict[str, Any]]:
    return [c.kwargs for c in mock.call_args_list]


def test_missing_token(client: PlaidClient) -> None:
    with pytest.raises(TokenNotFoundError):
        client.get_accounts("nope")


def test_get_accounts(client: PlaidClient, api: MagicMock) -> None:
    client.get_accounts("bank")
    api.accounts.get.assert_called_once_with(access_token="access-sandbox-123")


def test_plaid_error_code() -> None:
    assert plaid_error_code(api_error("ITEM_LOGIN_REQUIRED")) == "ITEM_LOGIN_REQUIRED"
    assert plaid_error_code(ApiError(status_code=502, body="Bad Gateway")) is None


def test_sync_accumulates_pages(client: PlaidClient, api: MagicMock) -> None:
    api.transactions.sync.side_effect = [
        sync_page(["t1"], "c1", True),
        sync_page(["t2"], "c2", False),
    ]
    result = client.sync_transactions("bank", cursor="c0")
    assert result.added == ["t1", "t2"]
    assert result.next_cursor == "c2"
    assert result.accounts == ["acct"]
    assert [k["cursor"] for k in kwargs(api.transactions.sync)] == ["c0", "c1"]
    options = api.transactions.sync.call_args.kwargs["options"]
    assert options["personal_finance_category_version"] == "v2"
    assert "account_id" not in options


def test_sync_restarts_on_mutation(client: PlaidClient, api: MagicMock) -> None:
    api.transactions.sync.side_effect = [
        sync_page(["t1"], "c1", True),
        api_error("TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION"),
        sync_page(["t1"], "c1", True),
        sync_page(["t2"], "c2", False),
    ]
    result = client.sync_transactions("bank")
    assert result.added == ["t1", "t2"]
    assert [k["cursor"] for k in kwargs(api.transactions.sync)] == ["", "c1", "", "c1"]


def test_sync_other_errors_propagate(client: PlaidClient, api: MagicMock) -> None:
    api.transactions.sync.side_effect = api_error("ITEM_LOGIN_REQUIRED")
    with pytest.raises(ApiError):
        client.sync_transactions("bank")


def test_get_transactions_paginates(client: PlaidClient, api: MagicMock) -> None:
    api.transactions.get.side_effect = [
        pager(get_page(["a", "b"], 3, accounts=[])),
        pager(get_page(["c"], 3, accounts=[{"account_id": "acct"}])),
    ]
    response = client.get_transactions("bank", START, END, account_ids=["x"])
    assert ids(response.transactions) == ["a", "b", "c"]
    assert ids(response.accounts, "account_id") == ["acct"]
    calls = kwargs(api.transactions.get)
    assert [c["options"]["offset"] for c in calls] == [0, 2]
    assert calls[0]["options"]["account_ids"] == ["x"]
    assert calls[0]["start_date"] == START


def test_get_transactions_stops_on_empty_page(client: PlaidClient, api: MagicMock) -> None:
    api.transactions.get.return_value = pager(get_page([], 5))
    assert client.get_transactions("bank", START, END).transactions == []
    assert api.transactions.get.call_count == 1


def test_get_investment_transactions(client: PlaidClient, api: MagicMock) -> None:
    api.investments.get_transactions.return_value = pager(
        InvestmentsTransactionsGetResponse.model_construct(
            investment_transactions=[{"investment_transaction_id": "i1"}],
            total_investment_transactions=1,
            securities=[{"security_id": "s"}],
        )
    )
    response = client.get_investment_transactions("bank", START, END)
    assert ids(response.investment_transactions, "investment_transaction_id") == ["i1"]
    assert ids(response.securities, "security_id") == ["s"]


def test_create_link_token_new_item(client: PlaidClient, api: MagicMock) -> None:
    api.link.create_token.return_value = SimpleNamespace(link_token="link-123")
    assert client.create_link_token(["investments"]) == "link-123"
    call = api.link.create_token.call_args.kwargs
    assert call["products"] == ["investments"]
    assert call["user"] == {"client_user_id": "beancount-yapp-user"}
    assert "access_token" not in call
    assert "transactions" not in call


def test_create_link_token_transactions_history(client: PlaidClient, api: MagicMock) -> None:
    client.create_link_token()
    call = api.link.create_token.call_args.kwargs
    assert call["products"] == ["transactions"]
    assert call["transactions"] == {"days_requested": 730}


def test_create_link_token_update_mode(client: PlaidClient, api: MagicMock) -> None:
    api.link.create_token.return_value = SimpleNamespace(link_token="link-456")
    client.create_link_token(update_profile="bank")
    call = api.link.create_token.call_args.kwargs
    assert call["access_token"] == "access-sandbox-123"
    assert "products" not in call
    assert "update" not in call


def test_create_link_token_account_selection(client: PlaidClient, api: MagicMock) -> None:
    client.create_link_token(update_profile="bank", account_selection=True)
    call = api.link.create_token.call_args.kwargs
    assert call["access_token"] == "access-sandbox-123"
    assert call["update"] == {"account_selection_enabled": True}


def test_exchange_public_token_stores(
    client: PlaidClient, api: MagicMock, tokens: MemoryTokenStore
) -> None:
    api.item.exchange_public_token.return_value = SimpleNamespace(access_token="access-new")
    assert client.exchange_public_token("broker", "public-xyz") == "access-new"
    api.item.exchange_public_token.assert_called_once_with(public_token="public-xyz")
    assert tokens.get("broker") == "access-new"


def test_remove_item_forgets_token(
    client: PlaidClient, api: MagicMock, tokens: MemoryTokenStore
) -> None:
    client.remove_item("bank")
    api.item.remove.assert_called_once_with(access_token="access-sandbox-123")
    assert tokens.get("bank") is None


def test_sync_pages_returns_raw_pages(client: PlaidClient, api: MagicMock) -> None:
    api.transactions.sync.side_effect = [
        sync_page(["t1"], "c1", True),
        api_error("TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION"),
        sync_page(["t1"], "c1", True),
        sync_page(["t2"], "c2", False),
    ]
    pages = client.sync_pages("bank", "c0", account_id="acct")
    assert [p.next_cursor for p in pages] == ["c1", "c2"]
    assert api.transactions.sync.call_args.kwargs["options"]["account_id"] == "acct"


def test_iter_transaction_pages(client: PlaidClient, api: MagicMock) -> None:
    api.transactions.get.side_effect = [
        pager(get_page(["a", "b"], 3)),
        pager(get_page(["c"], 3)),
    ]
    pages = list(client.iter_transaction_pages("bank", START, END, ["x"]))
    assert [ids(p.transactions) for p in pages] == [["a", "b"], ["c"]]


def test_get_item(client: PlaidClient, api: MagicMock) -> None:
    client.get_item("bank")
    api.item.get.assert_called_once_with(access_token="access-sandbox-123")


def test_get_institution(client: PlaidClient, api: MagicMock) -> None:
    client.get_institution("ins_1")
    api.institutions.get_by_id.assert_called_once_with(
        institution_id="ins_1",
        country_codes=["US"],
        options={
            "include_optional_metadata": True,
            "include_status": True,
            "include_auth_metadata": True,
        },
    )
