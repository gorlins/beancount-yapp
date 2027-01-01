import json
from decimal import Decimal
from pathlib import Path

import pytest
from beancount import loader
from beancount.core import data
from beancount.parser import printer
from beangulp.extract import DUPLICATE

from beancount_yapp.importers import PlaidTransactionImporter

HEADER = """
plugin "beancount_yapp.plugins.intraday_balances"
2026-01-01 open Assets:Bank:Checking
2026-01-01 open Assets:Bank:Checking:Sub
2026-01-01 open Equity:Other
2026-01-05 * "Opening"
  Assets:Bank:Checking  10.00 USD
  Equity:Other
"""


def txn(posted: str | None, date: str = "2026-01-10", account: str = "Assets:Bank:Checking") -> str:
    meta = f'  plaid_datetime: "{posted}"\n' if posted else ""
    return f'{date} * "Deposit"\n{meta}  {account}  5.00 USD\n  Equity:Other\n'


def balance(
    number: str = "10.00", date: str = "2026-01-11", as_of: str = "2026-01-10T12:00:00+00:00"
) -> str:
    return f'{date} balance Assets:Bank:Checking  {number} USD\n  plaid_as_of: "{as_of}"\n'


def load(*parts: str) -> tuple[data.Balance, list[object]]:
    entries, errors, _ = loader.load_string(HEADER + "\n".join(parts))
    (bal,) = [e for e in entries if isinstance(e, data.Balance)]
    return bal, errors


@pytest.mark.parametrize("account", ["Assets:Bank:Checking", "Assets:Bank:Checking:Sub"])
def test_adds_transaction_posted_after_balance(account: str) -> None:
    bal, errors = load(balance(), txn("2026-01-10T14:00:00Z", account=account))
    assert errors == []
    assert str(bal.date) == "2026-01-11"
    assert bal.amount.number == Decimal("15.00")
    assert bal.meta["plaid_reported_balance"] == Decimal("10.00")


@pytest.mark.parametrize(
    "posted",
    [
        "2026-01-10T10:00:00Z",
        "2026-01-10T14:00:00+05:00",  # 09:00 UTC
        None,
        "2026-01-10T00:00:00Z",
    ],
)
def test_earlier_or_untimed_transaction_is_already_included(posted: str | None) -> None:
    bal, errors = load(balance("15.00"), txn(posted))
    assert errors == []
    assert bal.amount.number == Decimal("15.00")
    assert bal.meta["plaid_reported_balance"] == Decimal("15.00")


def test_midnight_is_not_a_time() -> None:
    # 2026-01-10 in New York: midnight UTC on the 11th would be after the balance.
    bal, errors = load(balance("15.00"), txn("2026-01-11T00:00:00Z"))
    assert errors == []
    assert bal.amount.number == Decimal("15.00")


def test_transaction_on_or_after_assertion_date_is_not_added() -> None:
    bal, errors = load(balance(), txn("2026-01-11T14:00:00Z", date="2026-01-11"))
    assert errors == []
    assert bal.amount.number == Decimal("10.00")


def test_utc_times_on_the_day_after_the_local_date() -> None:
    # 20:00 and 21:00 on 2026-01-10 in New York.
    bal, errors = load(
        balance(as_of="2026-01-11T01:00:00+00:00"),
        txn("2026-01-11T02:00:00Z"),
    )
    assert errors == []
    assert bal.amount.number == Decimal("15.00")


def test_already_adjusted_balance_is_recomputed() -> None:
    late = txn("2026-01-10T14:00:00Z")
    first, _ = load(balance(), late)
    again, errors = load(printer.format_entry(first), late)
    assert errors == []
    assert again.amount.number == Decimal("15.00")

    # The transaction was since removed: back to what Plaid reported.
    without, errors = load(printer.format_entry(first))
    assert errors == []
    assert without.amount.number == Decimal("10.00")


def test_wrong_balance_still_fails() -> None:
    _, errors = load(balance("11.00"), txn("2026-01-10T14:00:00Z"))
    assert len(errors) == 1


def test_balance_without_plaid_time_is_untouched() -> None:
    bal, errors = load(
        "2026-01-11 balance Assets:Bank:Checking  15.00 USD\n", txn("2026-01-10T14:00:00Z")
    )
    assert errors == []
    assert bal.amount.number == Decimal("15.00")


def test_other_currency_is_not_added() -> None:
    bal, errors = load(balance(), txn("2026-01-10T14:00:00Z").replace("USD", "EUR"))
    assert errors == []
    assert bal.amount.number == Decimal("10.00")


def test_imported_downloads(tmp_path: Path) -> None:
    """A noon download, then one with a transaction that posted at 14:00."""
    importer = PlaidTransactionImporter("Assets:Bank:Checking", "acct-1")

    def download(name: str, response_time: str, current: float, added: list[object]) -> str:
        path = tmp_path / name
        path.write_text(
            json.dumps(
                {
                    "account_id": "acct-1",
                    "response_time": response_time,
                    "accounts": [
                        {
                            "account_id": "acct-1",
                            "type": "depository",
                            "balances": {"current": current, "iso_currency_code": "USD"},
                        }
                    ],
                    "added": added,
                }
            )
        )
        return str(path)

    deposit = {
        "transaction_id": "t1",
        "date": "2026-01-10",
        "datetime": "2026-01-10T14:00:00Z",
        "amount": -5.0,
        "name": "Deposit",
    }
    ledger = HEADER
    for path in (
        download("1.json", "2026-01-10T12:00:00+00:00", 10.0, []),
        download("2.json", "2026-01-12T12:00:00+00:00", 15.0, [deposit]),
    ):
        existing, _, _ = loader.load_string(ledger)
        extracted = importer.extract(path, existing)
        importer.deduplicate(extracted, existing)
        for entry in extracted:
            assert DUPLICATE not in entry.meta
            text = printer.format_entry(entry)
            if isinstance(entry, data.Transaction):
                text += "  Equity:Other\n"
            ledger += "\n" + text

    entries, errors, _ = loader.load_string(ledger)
    assert errors == []
    balances = [e.amount.number for e in entries if isinstance(e, data.Balance)]
    assert balances == [Decimal("15.0"), Decimal("15.0")]
