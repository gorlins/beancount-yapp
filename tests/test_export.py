import datetime
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from beancount_yapp.cli import main
from beancount_yapp.client import PlaidClient, SyncResult
from beancount_yapp.export import latest_sync_cursor, to_plain, write_response
from beancount_yapp.importers import TransactionsImporter

WHEN = datetime.datetime(2026, 1, 31, 12, tzinfo=datetime.UTC)

ACCOUNTS = [
    {"account_id": "a1", "type": "depository", "balances": {"current": 10}},
    {"account_id": "a2", "type": "credit", "balances": {"current": 5}},
]


def txn(tid: str, account_id: str, day: int) -> dict[str, object]:
    return {
        "transaction_id": tid,
        "account_id": account_id,
        "date": datetime.date(2026, 1, day),
        "amount": 3.5,
        "name": "Coffee",
        "pending": False,
    }


GET_RESPONSE = {
    "accounts": ACCOUNTS,
    "transactions": [txn("t1", "a1", 5), txn("t2", "a2", 6)],
    "total_transactions": 2,
    "request_id": "req",
}


def test_to_plain_handles_models_dates_and_dataclasses() -> None:
    model = MagicMock()
    model.to_dict.return_value = {"d": datetime.date(2026, 1, 1), "n": [1, None]}
    assert to_plain(model) == {"d": "2026-01-01", "n": [1, None]}
    assert to_plain(SyncResult(next_cursor="c"))["next_cursor"] == "c"


def test_write_response_is_raw(tmp_path: Path) -> None:
    path = write_response(GET_RESPONSE, tmp_path, "My Bank", "transactions", response_time=WHEN)
    assert path.name == "2026-01-31.my-bank.transactions.json"
    doc = json.loads(path.read_text())
    assert doc["request_id"] == "req"
    assert len(doc["transactions"]) == 2
    assert doc["response_time"] == WHEN.isoformat()

    again = write_response(GET_RESPONSE, tmp_path, "My Bank", "transactions", response_time=WHEN)
    assert again != path and again.exists()

    with pytest.raises(ValueError):
        write_response(GET_RESPONSE, tmp_path, "x", "holdings")


def test_get_file_roundtrip(tmp_path: Path) -> None:
    path = str(write_response(GET_RESPONSE, tmp_path, "bank", "transactions", response_time=WHEN))
    imp = TransactionsImporter({"a1": "Assets:Checking", "a2": "Liabilities:Card"})
    assert imp.identify(path)
    entries = imp.extract(path, [])
    assert [e.meta.get("plaid_id") for e in entries] == ["t1", "t2", None, None]


def test_sync_file_roundtrip_and_cursor(tmp_path: Path) -> None:
    result = SyncResult(added=[txn("t1", "a1", 5)], accounts=ACCOUNTS, next_cursor="cur-1")
    path = str(write_response(result, tmp_path, "bank", "sync", response_time=WHEN))
    imp = TransactionsImporter({"a1": "Assets:Checking"})
    assert imp.identify(path)
    assert latest_sync_cursor(tmp_path, "bank") == "cur-1"
    assert latest_sync_cursor(tmp_path, "other") == ""


def test_investments_file_not_identified_by_transactions_importer(tmp_path: Path) -> None:
    resp = {"accounts": ACCOUNTS, "investment_transactions": [], "securities": []}
    path = str(write_response(resp, tmp_path, "broker", "investments", response_time=WHEN))
    assert not TransactionsImporter({"a1": "Assets:Broker"}).identify(path)


def test_cli_download_get(client: PlaidClient, api: MagicMock, tmp_path: Path) -> None:
    api.transactions_get.return_value = dict(GET_RESPONSE)
    argv = ["download", "bank", "-o", str(tmp_path), "--start", "2026-01-01", "--end", "2026-01-31"]
    assert main(argv, client=client) == 0
    (path,) = tmp_path.glob("*.bank.transactions.json")
    (req,), _ = api.transactions_get.call_args
    assert req.start_date == datetime.date(2026, 1, 1)


def test_cli_download_investments(client: PlaidClient, api: MagicMock, tmp_path: Path) -> None:
    api.investments_transactions_get.return_value = {
        "accounts": ACCOUNTS,
        "investment_transactions": [],
        "total_investment_transactions": 0,
        "securities": [],
    }
    assert main(["download", "bank", "investments", "-o", str(tmp_path)], client=client) == 0
    assert list(tmp_path.glob("*.bank.investments.json"))


def test_cli_download_sync_continues_from_last_cursor(
    client: PlaidClient, api: MagicMock, tmp_path: Path
) -> None:
    page = {
        "added": [],
        "modified": [],
        "removed": [],
        "accounts": ACCOUNTS,
        "has_more": False,
    }
    api.transactions_sync.side_effect = [
        {**page, "next_cursor": "c1"},
        {**page, "next_cursor": "c2"},
    ]
    assert main(["download", "bank", "sync", "-o", str(tmp_path)], client=client) == 0
    assert main(["download", "bank", "sync", "-o", str(tmp_path)], client=client) == 0
    cursors = [c.args[0].cursor for c in api.transactions_sync.call_args_list]
    assert cursors == ["", "c1"]
    assert latest_sync_cursor(tmp_path, "bank") == "c2"
