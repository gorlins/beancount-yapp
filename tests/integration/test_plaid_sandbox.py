"""End-to-end tests against the Plaid sandbox: download with ``bean-yapp``, then import.

See ``conftest.py`` for how to run them.
"""

from __future__ import annotations

import copy
import datetime
import io
import json
from pathlib import Path
from typing import Any

import plaid
import pytest
from beancount import loader
from beancount.core import data
from beancount.parser import printer
from beangulp import extract
from plaid import model_utils
from plaid.model.investments_transactions_get_response import InvestmentsTransactionsGetResponse
from plaid.model.transactions_get_response import TransactionsGetResponse
from plaid.model.transactions_sync_response import TransactionsSyncResponse

from beancount_yapp.categories import CategoryMapper
from beancount_yapp.cli import main
from beancount_yapp.client import PlaidClient
from beancount_yapp.export import latest_sync_cursor
from beancount_yapp.importers import (
    PlaidImporter,
    PlaidInvestmentImporter,
    PlaidTransactionImporter,
)

from .conftest import PROFILE, retry_not_ready

pytestmark = pytest.mark.plaid_sandbox

MODELS = {
    "transactions": TransactionsGetResponse,
    "sync": TransactionsSyncResponse,
    "investments": InvestmentsTransactionsGetResponse,
}
ADDED_KEYS = ("response_time", "account_id")
#: Opening date for the generated ledgers, before any sandbox transaction.
OPEN_DATE = datetime.date.today() - datetime.timedelta(days=3 * 365)


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())  # type: ignore[no-any-return]


def kind_of(path: Path) -> str:
    return path.name.split(".")[-3]


def assert_plaid_shape(path: Path) -> None:
    """The file is a Plaid response plus ``response_time`` and ``account_id``."""
    doc = load(path)
    assert set(ADDED_KEYS) <= doc.keys()
    raw = {k: v for k, v in doc.items() if k not in ADDED_KEYS}
    model_utils.validate_and_convert_types(
        copy.deepcopy(raw),
        (MODELS[kind_of(path)],),
        ["received_data"],
        True,
        True,
        configuration=plaid.Configuration(),
    )


def beancount_account(account: dict[str, Any]) -> str:
    root = "Liabilities" if account["type"] in ("credit", "loan") else "Assets"
    return f"{root}:Sandbox:Acct{account['account_id'][:6].upper()}"


def importers(
    accounts: list[dict[str, Any]], commodities: dict[str, str] | None = None
) -> list[PlaidImporter]:
    categorize = CategoryMapper()
    imps: list[PlaidImporter] = []
    for acct in accounts:
        name = beancount_account(acct)
        if acct["type"] == "investment":
            imps.append(PlaidInvestmentImporter(name, acct["account_id"], commodities=commodities))
        else:
            imps.append(
                PlaidTransactionImporter(
                    name, acct["account_id"], categorize=categorize, tz=datetime.UTC
                )
            )
    return imps


def download(client: PlaidClient, out: Path, *args: str) -> list[Path]:
    before = set(out.glob("*.json"))
    argv = ["download", PROFILE, *args, "-o", str(out)]
    assert retry_not_ready(lambda: main(argv, client=client)) == 0
    return sorted(set(out.glob("*.json")) - before)


def run_extract(
    paths: list[Path], accounts: list[dict[str, Any]], commodities: dict[str, str] | None = None
) -> data.Entries:
    """Identify, extract and deduplicate like ``beangulp extract``."""
    imps = importers(accounts, commodities)
    extracted = []
    for path in paths:
        matches = [imp for imp in imps if imp.identify(str(path))]
        assert len(matches) == 1, f"{path.name} claimed by {len(matches)} importers"
        (imp,) = matches
        entries = extract.extract_from_file(imp, str(path), [])
        extracted.append((str(path), entries, imp.account(str(path)), imp))
    extract.sort_extracted_entries(extracted)
    existing: data.Entries = []
    for _, entries, _, imp in extracted:
        imp.deduplicate(entries, existing)
        existing.extend(entries)
    return [e for e in existing if extract.DUPLICATE not in e.meta]


def assert_loads_cleanly(entries: data.Entries) -> None:
    """The entries, with opens and pads added, form a ledger with no errors."""
    accounts = {p.account for e in entries if isinstance(e, data.Transaction) for p in e.postings}
    balanced = {e.account for e in entries if isinstance(e, data.Balance)}
    out = io.StringIO()
    for account in sorted(accounts | balanced | {"Equity:Opening"}):
        out.write(f"{OPEN_DATE} open {account}\n")
    for account in sorted(balanced):
        out.write(f"{OPEN_DATE} pad {account} Equity:Opening\n")
    printer.print_entries(entries, file=out)
    _, errors, _ = loader.load_string(out.getvalue())
    assert not errors, [printer.format_error(e) for e in errors]


def transactions(entries: data.Entries) -> list[data.Transaction]:
    return [e for e in entries if isinstance(e, data.Transaction)]


def test_accounts(sandbox_accounts: list[dict[str, Any]]) -> None:
    types = {a["type"] for a in sandbox_accounts}
    assert {"depository", "credit", "investment"} <= types


def test_sync_download_and_import(
    sandbox_client: PlaidClient, sandbox_accounts: list[dict[str, Any]], tmp_path: Path
) -> None:
    files = download(sandbox_client, tmp_path, "sync")
    assert files
    for path in files:
        assert_plaid_shape(path)

    entries = run_extract(files, sandbox_accounts)
    txns = transactions(entries)
    assert txns
    assert all("plaid_id" in t.meta for t in txns)
    assert len({t.meta["plaid_id"] for t in txns}) == len(txns)
    assert_loads_cleanly(entries)

    # Plaid gives an empty cursor for accounts it has no transactions for yet
    # (e.g. loans). A second sync continues from each saved cursor, so nothing
    # already downloaded comes again. It may still bring new transactions: the
    # sandbox can post some (e.g. to its CD) after the historical pull reports
    # complete, so "nothing new" isn't something Plaid promises.
    synced = {load(p)["account_id"] for p in files}
    with_cursor = {a for a in synced if latest_sync_cursor(tmp_path, a)}
    assert with_cursor
    first_ids = {t["transaction_id"] for p in files for t in load(p)["added"]}
    again = download(sandbox_client, tmp_path, "sync")
    assert {load(p)["account_id"] for p in again} == synced
    for path in again:
        assert_plaid_shape(path)
        doc = load(path)
        assert not first_ids & {t["transaction_id"] for t in doc["added"]}


def test_get_download_and_import(
    sandbox_client: PlaidClient, sandbox_accounts: list[dict[str, Any]], tmp_path: Path
) -> None:
    files = download(sandbox_client, tmp_path, "transactions", "--days", "365")
    assert files
    for path in files:
        assert_plaid_shape(path)

    entries = run_extract(files, sandbox_accounts)
    assert transactions(entries)
    assert_loads_cleanly(entries)


def test_investments_download_and_import(
    sandbox_client: PlaidClient, sandbox_accounts: list[dict[str, Any]], tmp_path: Path
) -> None:
    files = download(sandbox_client, tmp_path, "investments", "--days", "730")
    assert files
    for path in files:
        assert_plaid_shape(path)
        assert load(path)["investment_transactions"]

    # Sandbox funds have no ticker; name them as a user would in `commodities`.
    commodities = {
        sec["security_id"]: f"FUND{sec['security_id'][:8].upper()}"
        for path in files
        for sec in load(path)["securities"]
        if not sec.get("ticker_symbol")
    }
    entries = run_extract(files, sandbox_accounts, commodities)
    assert transactions(entries)
