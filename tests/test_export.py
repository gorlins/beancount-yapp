import datetime
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from beancount_yapp.cli import main
from beancount_yapp.client import PlaidClient
from beancount_yapp.export import (
    account_label,
    file_name,
    latest_sync_cursor,
    to_plain,
    write_pages,
)
from beancount_yapp.importers import PlaidTransactionImporter

WHEN = datetime.datetime(2026, 1, 31, 12, tzinfo=datetime.UTC)

CHECKING = {
    "account_id": "chkAAAA1111zzzz",
    "name": "Plaid Checking",
    "mask": "0000",
    "type": "depository",
    "balances": {"current": 10},
}
CARD = {
    "account_id": "crdBBBB2222yyyy",
    "name": "Card",
    "mask": None,
    "type": "credit",
    "balances": {"current": 5},
}
BROKER = {"account_id": "invCCCC3333xxxx", "name": "IRA", "type": "investment", "balances": {}}
ACCOUNTS = [CHECKING, CARD, BROKER]


def txn(tid: str, account_id: str, day: int) -> dict[str, object]:
    return {
        "transaction_id": tid,
        "account_id": account_id,
        "date": datetime.date(2026, 1, day),
        "amount": 3.5,
        "name": "Coffee",
        "pending": False,
    }


def sync_page(account: dict[str, object], cursor: str, has_more: bool) -> dict[str, object]:
    return {
        "added": [txn(f"t-{cursor}", str(account["account_id"]), 5)],
        "modified": [],
        "removed": [],
        "accounts": [account],
        "next_cursor": cursor,
        "has_more": has_more,
    }


def test_to_plain_handles_models_and_dates() -> None:
    model = MagicMock()
    model.to_dict.return_value = {"d": datetime.date(2026, 1, 1), "n": [1, None]}
    assert to_plain(model) == {"d": "2026-01-01", "n": [1, None]}


def test_file_name_schema() -> None:
    assert account_label(CHECKING) == "plaid-checking-0000-chkAAAA1"
    assert account_label(CARD) == "card-crdBBBB2"
    assert account_label({"account_id": "x" * 30}) == "x" * 8
    local = WHEN.astimezone(datetime.timezone(datetime.timedelta(hours=-5)))
    assert (
        file_name(local, CHECKING, "sync", 3)
        == "2026-01-31T120000Z.plaid-checking-0000-chkAAAA1.sync.0003.json"
    )
    with pytest.raises(ValueError):
        file_name(WHEN, CHECKING, "holdings", 1)


def test_write_pages_one_file_per_page(tmp_path: Path) -> None:
    pages = [sync_page(CHECKING, "c1", True), sync_page(CHECKING, "c2", False)]
    paths = write_pages(pages, tmp_path, CHECKING, "sync", response_time=WHEN)
    assert [p.name.split(".")[-2] for p in paths] == ["0001", "0002"]
    doc = json.loads(paths[1].read_text())
    assert doc["account_id"] == CHECKING["account_id"]
    assert doc["response_time"] == WHEN.isoformat()
    assert doc["next_cursor"] == "c2"
    # Never overwrite: same download time again is an error, not a renamed file.
    with pytest.raises(FileExistsError):
        write_pages(pages, tmp_path, CHECKING, "sync", response_time=WHEN)


def test_latest_sync_cursor_is_per_account(tmp_path: Path) -> None:
    assert latest_sync_cursor(tmp_path, CHECKING["account_id"]) == ""
    later = WHEN + datetime.timedelta(days=1)
    write_pages([sync_page(CHECKING, "a1", False)], tmp_path, CHECKING, "sync", response_time=WHEN)
    write_pages(
        [sync_page(CHECKING, "a2", True), sync_page(CHECKING, "a3", False)],
        tmp_path,
        CHECKING,
        "sync",
        response_time=later,
    )
    write_pages([sync_page(CARD, "b1", False)], tmp_path, CARD, "sync", response_time=later)
    assert latest_sync_cursor(tmp_path, CHECKING["account_id"]) == "a3"
    assert latest_sync_cursor(tmp_path, CARD["account_id"]) == "b1"


def test_pages_import_exclusively_and_dedupe_balances(tmp_path: Path) -> None:
    pages = [sync_page(CHECKING, "c1", True), sync_page(CHECKING, "c2", False)]
    paths = [str(p) for p in write_pages(pages, tmp_path, CHECKING, "sync", response_time=WHEN)]
    (card_path,) = write_pages([sync_page(CARD, "d1", False)], tmp_path, CARD, "sync")

    checking = PlaidTransactionImporter("Assets:Checking", CHECKING["account_id"])
    card = PlaidTransactionImporter("Liabilities:Card", CARD["account_id"])
    assert all(checking.identify(p) and not card.identify(p) for p in paths)
    assert card.identify(str(card_path)) and not checking.identify(str(card_path))

    existing: list = []
    for p in paths:  # as beangulp does: dedupe each file against what came before
        entries = checking.extract(p, existing)
        checking.deduplicate(entries, existing)
        existing.extend(entries)
    balances = [e for e in existing if type(e).__name__ == "Balance"]
    assert len(balances) == 2
    assert sum("__duplicate__" in b.meta for b in balances) == 1


def _accounts_response() -> dict[str, object]:
    return {"accounts": ACCOUNTS}


def test_cli_download_get_per_account(client: PlaidClient, api: MagicMock, tmp_path: Path) -> None:
    api.accounts_get.return_value = _accounts_response()

    def transactions_get(req: object) -> dict[str, object]:
        (acct_id,) = req.options.account_ids  # type: ignore[attr-defined]
        acct = next(a for a in ACCOUNTS if a["account_id"] == acct_id)
        return {"accounts": [acct], "transactions": [txn("t", acct_id, 5)], "total_transactions": 1}

    api.transactions_get.side_effect = transactions_get
    argv = ["download", "bank", "-o", str(tmp_path), "--start", "2026-01-01", "--end", "2026-01-31"]
    assert main(argv, client=client) == 0
    names = sorted(p.name.split(".", 1)[1] for p in tmp_path.glob("*.json"))
    # investment account skipped for transactions
    assert names == [
        "card-crdBBBB2.transactions.0001.json",
        "plaid-checking-0000-chkAAAA1.transactions.0001.json",
    ]


def test_cli_download_investments_only_investment_accounts(
    client: PlaidClient, api: MagicMock, tmp_path: Path
) -> None:
    api.accounts_get.return_value = _accounts_response()
    api.investments_transactions_get.return_value = {
        "accounts": [BROKER],
        "investment_transactions": [],
        "total_investment_transactions": 0,
        "securities": [],
    }
    assert main(["download", "bank", "investments", "-o", str(tmp_path)], client=client) == 0
    (path,) = tmp_path.glob("*.json")
    assert ".ira-invCCCC3.investments.0001." in path.name
    (req,), _ = api.investments_transactions_get.call_args
    assert req.options.account_ids == [BROKER["account_id"]]


def test_cli_download_sync_resumes_each_account(
    client: PlaidClient, api: MagicMock, tmp_path: Path
) -> None:
    api.accounts_get.return_value = _accounts_response()
    write_pages(
        [sync_page(CHECKING, "chk-old", False)], tmp_path, CHECKING, "sync", response_time=WHEN
    )

    def transactions_sync(req: object) -> dict[str, object]:
        acct_id = req.options.account_id  # type: ignore[attr-defined]
        acct = next(a for a in ACCOUNTS if a["account_id"] == acct_id)
        return sync_page(acct, f"{acct_id[:3]}-new", False)

    api.transactions_sync.side_effect = transactions_sync
    argv = ["download", "bank", "sync", "-o", str(tmp_path), "--account", CHECKING["account_id"]]
    argv += ["--account", CARD["account_id"]]
    assert main(argv, client=client) == 0
    cursors = {
        c.args[0].options.account_id: c.args[0].cursor for c in api.transactions_sync.call_args_list
    }
    assert cursors == {CHECKING["account_id"]: "chk-old", CARD["account_id"]: ""}
    assert latest_sync_cursor(tmp_path, CHECKING["account_id"]) == "chk-new"


def test_cli_download_cursor_needs_single_account(
    client: PlaidClient, api: MagicMock, tmp_path: Path
) -> None:
    api.accounts_get.return_value = _accounts_response()
    assert (
        main(["download", "bank", "sync", "--cursor", "x", "-o", str(tmp_path)], client=client) == 1
    )
