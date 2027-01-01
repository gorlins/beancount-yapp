import datetime
import io
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from beancount import loader
from beancount.core import data
from beancount.parser import parser, printer
from beangulp.extract import DUPLICATE

from beancount_yapp.categories import CategoryMapper
from beancount_yapp.importers import PlaidImporter, PlaidTransactionImporter

ACCOUNT = "Liabilities:Card:Example"
ACCT_ID = "acct-card-1"
PFC_TRANSFER_IN = {"primary": "TRANSFER_IN", "detailed": "TRANSFER_IN_ACCOUNT_TRANSFER"}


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
    del doc["account_id"]  # not written by ``bean-yapp download``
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
    assert purchase.meta["plaid_pf_detailed"] == "FOOD_AND_DRINK_GROCERIES"
    assert purchase.meta["plaid_location_city"] == "Springfield"
    assert purchase.meta["plaid_location_lat"] == "40.1"
    assert purchase.meta["plaid_merchant_name"] == "Corner Grocer"
    assert "datetime" not in purchase.meta  # empty fields are skipped
    assert "plaid_location_region" not in purchase.meta
    assert all(k.startswith("plaid_") for k in purchase.meta if k not in ("filename", "lineno"))

    (bal,) = [e for e in entries if isinstance(e, data.Balance)]
    assert bal.date == datetime.date(2026, 2, 1)  # checked at the start of the next day
    assert bal.meta["plaid_as_of"] == "2026-01-31T12:00:00+00:00"
    assert bal.amount.number == Decimal("-42.5")  # credit balance is a liability

    for e in entries:
        data.sanity_check_types(e)
    assert imp.date(get_file) == datetime.date(2026, 1, 15)


def test_extract_skips_ignored_meta(tmp_path: Path) -> None:
    t = txn(
        "t1",
        "2026-01-10",
        5.0,
        merchant_name="Corner Grocer",
        account_owner="CARD 1234",
        authorized_date="2026-01-09",
        authorized_datetime="2026-01-09T18:30:00Z",
        pending_transaction_id="p1",
        datetime="2026-01-10T15:00:00Z",
        running_balance=37.5,
        website="grocer.example",
        transaction_type="place",
        payment_channel="in store",
        merchant_category_code="5411",
        location={"city": "Springfield", "region": "IL"},
        personal_finance_category={
            "primary": "FOOD_AND_DRINK",
            "detailed": "FOOD_AND_DRINK_GROCERIES",
            "version": "v2",
        },
    )
    path = write(tmp_path, "f.json", get_doc(transactions=[t]))

    (default,) = PlaidTransactionImporter(ACCOUNT, ACCT_ID, balance=False).extract(path, [])
    assert default.meta["datetime"] == "2026-01-10T15:00:00Z"  # not plaid_datetime
    keys = {k for k in default.meta if k.startswith("plaid_")}
    assert keys == {
        "plaid_id",
        "plaid_merchant_name",
        "plaid_payment_channel",
        "plaid_merchant_category_code",
        "plaid_location_city",
        "plaid_location_region",
        "plaid_pf_primary",
        "plaid_pf_detailed",
    }

    # A deprecated field is kept when the field replacing it is missing.
    del t["payment_channel"]
    old_path = write(tmp_path, "old.json", get_doc(transactions=[t]))
    (old,) = PlaidTransactionImporter(ACCOUNT, ACCT_ID, balance=False).extract(old_path, [])
    assert old.meta["plaid_transaction_type"] == "place"

    imp = PlaidTransactionImporter(
        ACCOUNT,
        ACCT_ID,
        balance=False,
        ignore_meta=["plaid_location_*", "plaid_merchant_category_code", "plaid_id"],
    )
    (entry,) = imp.extract(path, [])
    keys = {k for k in entry.meta if k.startswith("plaid_")}
    assert keys == {
        "plaid_id",  # never ignored: deduplication needs it
        "plaid_merchant_name",
        "plaid_payment_channel",
        "plaid_pf_primary",
        "plaid_pf_detailed",
    }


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


def test_sync_file_added_and_modified(tmp_path: Path) -> None:
    doc = {
        "account_id": ACCT_ID,
        "accounts": [account()],
        "added": [txn("t2", "2026-01-12", 10.0)],
        "modified": [txn("t1", "2026-01-10", 11.0)],  # changed since an earlier sync
        "removed": [{"transaction_id": "gone"}],
        "next_cursor": "c",
        "has_more": False,
    }
    path = write(tmp_path, "sync.json", doc)
    imp = PlaidTransactionImporter(ACCOUNT, ACCT_ID, balance=False)
    assert imp.identify(path)
    assert [t.meta["plaid_id"] for t in imp.extract(path, [])] == ["t1", "t2"]


@pytest.mark.parametrize(
    ("type_", "account_name", "current", "balance"),
    [
        # Checking: spent 12.34, deposited 100 -> 87.66 in the account.
        ("depository", "Assets:Bank:Checking", 87.66, "87.66"),
        # Credit card: spent 112.34, paid 100 -> 12.34 owed, a negative liability.
        ("credit", "Liabilities:Bank:Card", 12.34, "-12.34"),
    ],
)
def test_signs_for_debit_and_credit_accounts(
    tmp_path: Path, type_: str, account_name: str, current: float, balance: str
) -> None:
    """Plaid amounts are positive for money leaving the account, whatever its type."""
    spent = 12.34 if type_ == "depository" else 112.34
    doc = {
        "account_id": ACCT_ID,
        "accounts": [account(type_=type_, current=current)],
        "response_time": "2026-01-31T12:00:00+00:00",
        "transactions": [
            txn("in", "2026-01-12", -100.0, personal_finance_category=PFC_TRANSFER_IN),
            txn("out", "2026-01-10", spent),
        ],
    }
    imp = PlaidTransactionImporter(
        account_name, ACCT_ID, categorize=CategoryMapper(), tz=datetime.UTC
    )
    entries = imp.extract(write(tmp_path, "f.json", doc), [])
    out_txn, in_txn, bal = entries
    assert out_txn.postings[0].units.number == -Decimal(str(spent))  # spending reduces it
    assert in_txn.postings[0].units.number == Decimal("100.0")  # deposit / payment raises it
    assert bal.amount.number == Decimal(balance)

    # Starting from zero, the transactions add up to the balance Plaid reports.
    ledger = io.StringIO()
    for a in sorted({p.account for e in entries[:2] for p in e.postings}):
        ledger.write(f"2026-01-01 open {a}\n")
    printer.print_entries(entries, file=ledger)
    _, errors, _ = loader.load_string(ledger.getvalue())
    assert not errors, errors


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


def test_deduplicate_keeps_lookalike_with_different_plaid_id(tmp_path: Path) -> None:
    imp = PlaidTransactionImporter(ACCOUNT, ACCT_ID, categorize=CategoryMapper(), balance=False)
    # Two dinners at the same place two days apart, a few cents different.
    first = write(
        tmp_path,
        "a.json",
        {"accounts": [account()], "transactions": [txn("t-1", "2025-03-01", 20.10)]},
    )
    second = write(
        tmp_path,
        "b.json",
        {"accounts": [account()], "transactions": [txn("t-2", "2025-03-03", 20.40)]},
    )
    (old,) = imp.extract(first, [])
    (new,) = imp.extract(second, [])
    imp.deduplicate([new], [old])
    assert DUPLICATE not in new.meta


def test_deduplicate_heuristic_matches_entry_without_plaid_id(tmp_path: Path) -> None:
    imp = PlaidTransactionImporter(ACCOUNT, ACCT_ID, categorize=CategoryMapper(), balance=False)
    doc = {"accounts": [account()], "transactions": [txn("t-1", "2025-03-01", 20.10)]}
    (new,) = imp.extract(write(tmp_path, "a.json", doc), [])
    # The same purchase, imported earlier from a CSV statement and posted a day later.
    (csv_entry,) = imp.extract(write(tmp_path, "b.json", doc), [])
    csv_entry = csv_entry._replace(
        date=datetime.date(2025, 3, 2),
        meta={k: v for k, v in csv_entry.meta.items() if k != "plaid_id"},
    )
    imp.deduplicate([new], [csv_entry])
    assert new.meta[DUPLICATE] is csv_entry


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
