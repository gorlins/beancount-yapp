import datetime
import io
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from beancount.core import data
from beancount.parser import parser, printer
from beangulp.extract import DUPLICATE

from beancount_yapp.categories import CategoryMapper
from beancount_yapp.importers import PlaidImporter, PlaidTransactionImporter
from beancount_yapp.importers.transactions import plaid_payee

ACCOUNT = "Liabilities:Card:Example"
ACCT_ID = "acct-card-1"


def txn(tid: str, date: str, amount: float, **kw: Any) -> dict[str, Any]:
    t: dict[str, Any] = {
        "transaction_id": tid,
        "account_id": ACCT_ID,
        "date": date,
        "datetime": None,
        "amount": amount,
        "iso_currency_code": "USD",
        "name": f"Purchase {tid}",
        "merchant_name": None,
        "counterparties": [],
        "pending": False,
        "location": {"city": None, "lat": None, "lon": None},
        "personal_finance_category": {
            "primary": "FOOD_AND_DRINK",
            "detailed": "FOOD_AND_DRINK_GROCERIES",
        },
    }
    t.update(kw)
    return t


def account(acct_id: str = ACCT_ID, type_: str = "credit", **balances: Any) -> dict[str, Any]:
    return {
        "account_id": acct_id,
        "name": "Example Card",
        "mask": "1234",
        "type": type_,
        "balances": {"current": 42.5, "iso_currency_code": "USD", **balances},
    }


def write(tmp_path: Path, name: str, doc: Any) -> str:
    path = tmp_path / name
    path.write_text(json.dumps(doc) if not isinstance(doc, str) else doc)
    return str(path)


def get_doc(**extra: Any) -> dict[str, Any]:
    return {
        "account_id": ACCT_ID,
        "accounts": [account()],
        "response_time": "2026-01-31T12:00:00+00:00",
        # Plaid returns newest first
        "transactions": [
            txn("t3", "2026-01-20", 5.0, pending=True),
            txn(
                "t2",
                "2026-01-15",
                12.34,
                merchant_name="Corner Grocer",
                location={"city": "Springfield", "lat": 40.1, "lon": -75.2},
            ),
            txn("t1", "2026-01-10", -100.0, name="Payment, thank you"),
        ],
        "total_transactions": 3,
        **extra,
    }


@pytest.fixture
def get_file(tmp_path: Path) -> str:
    return write(tmp_path, "get.json", get_doc())


@pytest.fixture
def imp() -> PlaidTransactionImporter:
    return PlaidTransactionImporter(ACCOUNT, ACCT_ID, tz=datetime.UTC)


def test_base_is_abstract() -> None:
    with pytest.raises(TypeError):
        PlaidImporter(ACCOUNT, ACCT_ID)  # type: ignore[abstract]


def test_identify(imp: PlaidTransactionImporter, get_file: str, tmp_path: Path) -> None:
    assert imp.identify(get_file)
    assert not PlaidTransactionImporter(ACCOUNT, "other").identify(get_file)
    assert not imp.identify(write(tmp_path, "bad.json", "{not json"))
    assert not imp.identify(write(tmp_path, "list.json", [1, 2]))
    assert not imp.identify(write(tmp_path, "data.csv", "a,b"))
    inv = {"account_id": ACCT_ID, "accounts": [account()], "investment_transactions": []}
    assert not imp.identify(write(tmp_path, "inv.json", inv))


def test_identify_is_exclusive_per_account(tmp_path: Path) -> None:
    # Plaid may list several accounts; the top-level account_id decides.
    doc = get_doc(accounts=[account(), account("other")])
    path = write(tmp_path, "f.json", doc)
    assert PlaidTransactionImporter(ACCOUNT, ACCT_ID).identify(path)
    assert not PlaidTransactionImporter("Assets:Other", "other").identify(path)


def test_identify_requires_account_id(imp: PlaidTransactionImporter, tmp_path: Path) -> None:
    doc = get_doc()
    del doc["account_id"]  # not written by ``yapp download``
    assert not imp.identify(write(tmp_path, "f.json", doc))


def test_extract(imp: PlaidTransactionImporter, get_file: str) -> None:
    entries = imp.extract(get_file, [])
    txns = [e for e in entries if isinstance(e, data.Transaction)]

    assert [t.meta["plaid_id"] for t in txns] == ["t1", "t2"]  # pending skipped, oldest first
    payment, purchase = txns
    assert payment.postings[0].units.number == Decimal("100.0")
    assert purchase.postings[0].units.number == Decimal("-12.34")
    assert purchase.postings[0].account == ACCOUNT
    assert len(purchase.postings) == 1
    assert purchase.payee is None
    assert purchase.narration == "Purchase t2"
    assert purchase.meta["plaid_payee"] == "Corner Grocer"
    assert purchase.meta["plaid_pf_detailed"] == "FOOD_AND_DRINK_GROCERIES"
    assert purchase.meta["city"] == "Springfield"
    assert purchase.meta["lat"] == "40.1"
    assert "datetime" not in purchase.meta

    (bal,) = [e for e in entries if isinstance(e, data.Balance)]
    assert bal.date == datetime.date(2026, 2, 1)  # checked at the start of the next day
    assert bal.meta["plaid_as_of"] == "2026-01-31T12:00:00+00:00"
    assert bal.amount.number == Decimal("-42.5")  # credit balance is a liability

    for e in entries:
        data.sanity_check_types(e)
    assert imp.date(get_file) == datetime.date(2026, 1, 15)


def test_extract_ignores_other_accounts_transactions(
    imp: PlaidTransactionImporter, tmp_path: Path
) -> None:
    doc = get_doc()
    doc["transactions"].append(txn("x1", "2026-01-11", 1.0, account_id="other"))
    entries = imp.extract(write(tmp_path, "f.json", doc), [])
    assert "x1" not in [e.meta.get("plaid_id") for e in entries]


def test_extract_prints_and_parses(imp: PlaidTransactionImporter, get_file: str) -> None:
    buf = io.StringIO()
    printer.print_entries(imp.extract(get_file, []), file=buf)
    _, errors, _ = parser.parse_string(buf.getvalue())
    assert not errors


def test_balance_prefers_last_updated(imp: PlaidTransactionImporter, tmp_path: Path) -> None:
    doc = {
        "account_id": ACCT_ID,
        "accounts": [account(type_="depository", last_updated_datetime="2026-02-01T08:00:00Z")],
        "response_time": "2026-02-03T00:00:00Z",
        "transactions": [],
    }
    (bal,) = imp.extract(write(tmp_path, "d.json", doc), [])
    assert bal.date == datetime.date(2026, 2, 2)
    assert bal.amount.number == Decimal("42.5")
    assert imp.date(write(tmp_path, "d.json", doc)) is None


def test_balance_date_uses_time_zone(get_file: str) -> None:
    # 2026-01-31T12:00Z is still Jan 31 at UTC-5 but already Feb 1 at UTC+13.
    for hours, expected in [(-5, datetime.date(2026, 2, 1)), (13, datetime.date(2026, 2, 2))]:
        tz = datetime.timezone(datetime.timedelta(hours=hours))
        entries = PlaidTransactionImporter(ACCOUNT, ACCT_ID, tz=tz).extract(get_file, [])
        (bal,) = [e for e in entries if isinstance(e, data.Balance)]
        assert bal.date == expected


def test_balance_date_override(get_file: str) -> None:
    class SameDay(PlaidTransactionImporter):
        def balance_date(self, as_of: datetime.datetime) -> datetime.date:
            return as_of.date()

    (bal,) = [
        e for e in SameDay(ACCOUNT, ACCT_ID).extract(get_file, []) if isinstance(e, data.Balance)
    ]
    assert bal.date == datetime.date(2026, 1, 31)


def test_no_balance_option(get_file: str) -> None:
    entries = PlaidTransactionImporter(ACCOUNT, ACCT_ID, balance=False).extract(get_file, [])
    assert all(isinstance(e, data.Transaction) for e in entries)


def test_sync_file_modified_wins(tmp_path: Path) -> None:
    doc = {
        "account_id": ACCT_ID,
        "accounts": [account()],
        "added": [txn("t1", "2026-01-10", 10.0)],
        "modified": [txn("t1", "2026-01-10", 11.0)],
        "removed": [{"transaction_id": "gone"}],
        "next_cursor": "c",
        "has_more": False,
    }
    path = write(tmp_path, "sync.json", doc)
    imp = PlaidTransactionImporter(ACCOUNT, ACCT_ID, balance=False)
    assert imp.identify(path)
    (t,) = imp.extract(path, [])
    assert t.postings[0].units.number == Decimal("-11.0")


def test_categorize_adds_balancing_posting(get_file: str) -> None:
    imp = PlaidTransactionImporter(ACCOUNT, ACCT_ID, categorize=CategoryMapper(), balance=False)
    _, purchase = imp.extract(get_file, [])
    assert [p.account for p in purchase.postings] == [ACCOUNT, "Expenses:FoodAndDrink:Groceries"]
    assert sum(p.units.number for p in purchase.postings) == 0


def test_deduplicate_by_plaid_id(imp: PlaidTransactionImporter, get_file: str) -> None:
    existing = imp.extract(get_file, [])
    # Same transaction with a different date: only the id matches.
    old = existing[1]._replace(date=datetime.date(2025, 1, 1))
    new = imp.extract(get_file, [])
    imp.deduplicate(new, [old])
    assert DUPLICATE not in new[0].meta
    assert new[1].meta[DUPLICATE] is old


def test_deduplicate_balance_by_account_and_date(
    imp: PlaidTransactionImporter, get_file: str
) -> None:
    first = imp.extract(get_file, [])  # e.g. page 1 of a download
    second = imp.extract(get_file, [])  # page 2 repeats the same balance
    imp.deduplicate(second, list(first))
    (bal,) = [e for e in second if isinstance(e, data.Balance)]
    assert DUPLICATE in bal.meta


def test_deduplicate_balance_moved_by_hand(imp: PlaidTransactionImporter, get_file: str) -> None:
    (old,) = [e for e in imp.extract(get_file, []) if isinstance(e, data.Balance)]
    edited = old._replace(date=old.date + datetime.timedelta(days=3))  # fixed up in the ledger
    new = imp.extract(get_file, [])
    imp.deduplicate(new, [edited])
    (bal,) = [e for e in new if isinstance(e, data.Balance)]
    assert bal.meta[DUPLICATE] is edited


def test_plaid_payee() -> None:
    assert plaid_payee({"merchant_name": "Corner Cafe"}) == "Corner Cafe"
    two = {"merchant_name": None, "counterparties": [{"name": "A"}, {"name": "B"}]}
    assert plaid_payee(two) == "B"
    assert plaid_payee({}) is None
