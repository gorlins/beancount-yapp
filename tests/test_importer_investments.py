import datetime
import io
import json
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from beancount import loader
from beancount.core import data
from beancount.parser import printer
from beangulp.extract import DUPLICATE

from beancount_yapp.importers import PlaidInvestmentImporter, PlaidTransactionImporter
from beancount_yapp.importers.investments import account_component

ACCOUNT = "Assets:Broker"
ACCT_ID = "acct-inv-1"
SEC_ID = "sec-1"


def security(sec_id: str = SEC_ID, ticker: str | None = "ABC", **kw: Any) -> dict[str, Any]:
    return {
        "security_id": sec_id,
        "name": f"Security {ticker}",
        "ticker_symbol": ticker,
        "type": "equity",
        "close_price": 12.5,
        "close_price_as_of": "2026-01-30",
        "iso_currency_code": "USD",
        **kw,
    }


def inv(
    iid: str, date: str, type_: str, subtype: str, amount: float = 0, **kw: Any
) -> dict[str, Any]:
    t: dict[str, Any] = {
        "investment_transaction_id": iid,
        "account_id": ACCT_ID,
        "security_id": None,
        "date": date,
        "name": f"{subtype.upper()} {iid}",
        "quantity": 0.0,
        "amount": amount,
        "price": 0.0,
        "fees": 0.0,
        "type": type_,
        "subtype": subtype,
        "iso_currency_code": "USD",
        "cancel_transaction_id": None,
        "transaction_datetime": None,
    }
    t.update(kw)
    return t


def doc(*txns: dict[str, Any], securities: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "account_id": ACCT_ID,
        "accounts": [{"account_id": ACCT_ID, "type": "investment", "balances": {"current": 1}}],
        "response_time": "2026-01-31T12:00:00+00:00",
        "securities": [security()] if securities is None else securities,
        "investment_transactions": list(txns),
        "total_investment_transactions": len(txns),
    }


def write(tmp_path: Path, d: Any, name: str = "inv.json") -> str:
    path = tmp_path / name
    path.write_text(json.dumps(d))
    return str(path)


def buy(iid: str = "b1", qty: float = 10, price: float = 10, fees: float = 1, **kw: Any) -> Any:
    kw = {"amount": qty * price + fees, "security_id": SEC_ID, **kw}
    return inv(iid, "2026-01-10", "buy", "buy", quantity=qty, price=price, fees=fees, **kw)


def sell(iid: str = "s1", qty: float = 4, price: float = 12, fees: float = 1) -> Any:
    return inv(iid, "2026-01-20", "sell", "sell", -(qty * price - fees), security_id=SEC_ID,
               quantity=-qty, price=price, fees=fees)  # fmt: skip


@pytest.fixture
def imp() -> PlaidInvestmentImporter:
    return PlaidInvestmentImporter(ACCOUNT, ACCT_ID)


def txns(entries: data.Entries) -> list[data.Transaction]:
    return [e for e in entries if isinstance(e, data.Transaction)]


def postings(t: data.Transaction) -> dict[str, Any]:
    return {p.account: p for p in t.postings}


def test_identify_is_exclusive(imp: PlaidInvestmentImporter, tmp_path: Path) -> None:
    path = write(tmp_path, doc(buy()))
    assert imp.identify(path)
    assert not PlaidInvestmentImporter(ACCOUNT, "other").identify(path)
    assert not PlaidTransactionImporter(ACCOUNT, ACCT_ID).identify(path)
    txn_file = {"account_id": ACCT_ID, "accounts": [], "transactions": []}
    assert not imp.identify(write(tmp_path, txn_file, "t.json"))


def test_buy_at_price(imp: PlaidInvestmentImporter, tmp_path: Path) -> None:
    (t,) = txns(imp.extract(write(tmp_path, doc(buy())), []))
    p = postings(t)
    held = p["Assets:Broker:ABC"]
    assert held.units.number == 10 and held.units.currency == "ABC"
    assert held.cost.number_per == Decimal("10") and held.cost.currency == "USD"
    assert p["Assets:Broker:Cash"].units.number == Decimal("-101")
    assert p["Expenses:Investments:Fees"].units.number == Decimal("1")
    assert t.meta["plaid_id"] == "b1" and t.flag == "*"


def test_buy_at_total_cost_when_price_does_not_add_up(
    imp: PlaidInvestmentImporter, tmp_path: Path
) -> None:
    (t,) = txns(imp.extract(write(tmp_path, doc(buy(qty=3, price=33.33, amount=101.0))), []))
    cost = postings(t)["Assets:Broker:ABC"].cost
    assert cost.number_per is None and cost.number_total == Decimal("100.0")


def test_sell_books_against_lots_and_gains(imp: PlaidInvestmentImporter, tmp_path: Path) -> None:
    entries = imp.extract(write(tmp_path, doc(sell(), buy())), [])
    bought, sold = txns(entries)  # oldest first
    p = postings(sold)
    assert p["Assets:Broker:ABC"].units.number == Decimal("-4")
    assert p["Assets:Broker:ABC"].price.number == Decimal("12")
    assert p["Assets:Broker:Cash"].units.number == Decimal("47")
    assert p["Income:Investments:Gains"].units is None

    # The extract is a valid ledger: the sale books against the bought lot.
    out = io.StringIO()
    for a in sorted({p.account for t in (bought, sold) for p in t.postings} | {"Equity:Open"}):
        out.write(f"2026-01-01 open {a}\n")
    printer.print_entries(entries, file=out)
    loaded, errors, _ = loader.load_string(out.getvalue())
    assert not errors, errors
    (gains,) = [
        p for t in txns(loaded) for p in t.postings if p.account == "Income:Investments:Gains"
    ]
    assert gains.units.number == Decimal("-8")  # 4 * (12 - 10) less 1 fee each side


@pytest.mark.parametrize(
    ("type_", "subtype", "amount", "other"),
    [
        ("cash", "qualified dividend", -5.0, "Income:Investments:QualifiedDividend"),
        ("cash", "long-term capital gain", -7.0, "Income:Investments:LongTermCapitalGain"),
        ("cash", "interest", -0.5, "Income:Investments:Interest"),
        ("fee", "management fee", 3.0, "Expenses:Investments:Fees"),
    ],
)
def test_cash_transactions(
    imp: PlaidInvestmentImporter,
    tmp_path: Path,
    type_: str,
    subtype: str,
    amount: float,
    other: str,
) -> None:
    (t,) = txns(
        imp.extract(write(tmp_path, doc(inv("c1", "2026-01-05", type_, subtype, amount))), [])
    )
    p = postings(t)
    assert p["Assets:Broker:Cash"].units.number == -Decimal(str(amount))
    assert p[other].units.number == Decimal(str(amount))


def test_deposit_has_one_posting_unless_transfer_account(tmp_path: Path) -> None:
    path = write(tmp_path, doc(inv("d1", "2026-01-05", "cash", "deposit", -100.0)))
    (t,) = txns(PlaidInvestmentImporter(ACCOUNT, ACCT_ID).extract(path, []))
    assert [p.account for p in t.postings] == ["Assets:Broker:Cash"]
    imp = PlaidInvestmentImporter(ACCOUNT, ACCT_ID, transfer_account="Assets:Transfers")
    (t,) = txns(imp.extract(path, []))
    assert postings(t)["Assets:Transfers"].units.number == Decimal("-100")


def test_account_templates(tmp_path: Path) -> None:
    imp = PlaidInvestmentImporter(
        ACCOUNT,
        ACCT_ID,
        security_account="Assets:Holdings:{symbol}",
        cash_account="Assets:Holdings:Cash",
        income_account="Income:Broker:{symbol}:{subtype}",
    )
    div = inv("v1", "2026-01-15", "cash", "dividend", -2.0, security_id=SEC_ID)
    interest = inv("i1", "2026-01-16", "cash", "interest", -1.0)
    entries = imp.extract(write(tmp_path, doc(buy(), div, interest)), [])
    accounts = {p.account for t in txns(entries) for p in t.postings}
    assert {
        "Assets:Holdings:ABC",
        "Assets:Holdings:Cash",
        "Income:Broker:ABC:Dividend",
        "Income:Broker:USD:Interest",  # no security: symbol is the currency
    } <= accounts


def test_other_account_override(tmp_path: Path) -> None:
    class TaxesApart(PlaidInvestmentImporter):
        def other_account(self, t: Mapping[str, Any], fields: Mapping[str, str]) -> str | None:
            if t["subtype"] == "tax withheld":
                return "Expenses:Taxes:Withheld"
            return super().other_account(t, fields)

    tax = inv("x1", "2026-01-15", "fee", "tax withheld", 2.0)
    fee = inv("x2", "2026-01-15", "fee", "account fee", 3.0)
    entries = TaxesApart(ACCOUNT, ACCT_ID).extract(write(tmp_path, doc(tax, fee)), [])
    assert [t.postings[1].account for t in txns(entries)] == [
        "Expenses:Taxes:Withheld",
        "Expenses:Investments:Fees",
    ]


def test_transfer_and_cancel_flagged(imp: PlaidInvestmentImporter, tmp_path: Path) -> None:
    moved = inv("t1", "2026-01-05", "transfer", "transfer", 0.0, security_id=SEC_ID,
                quantity=5.0, price=11.0)  # fmt: skip
    cancel = inv("t2", "2026-01-06", "cancel", "buy", -101.0, cancel_transaction_id="b1")
    moved_in, cancelled = txns(imp.extract(write(tmp_path, doc(moved, cancel)), []))
    assert moved_in.flag == cancelled.flag == "!"
    assert postings(moved_in)["Assets:Broker:ABC"].cost.number_per == Decimal("11")
    assert cancelled.meta["plaid_cancel_transaction_id"] == "b1"
    assert moved_in.meta["plaid_security_id"] == SEC_ID
    assert moved_in.meta["plaid_type"] == "transfer"
    assert "plaid_quantity" not in moved_in.meta  # in the postings already


def test_cash_security_is_cash(imp: PlaidInvestmentImporter, tmp_path: Path) -> None:
    cash = security("cash-1", "CUR:USD", type="cash")
    sweep = inv("w1", "2026-01-05", "buy", "buy", 50.0, security_id="cash-1", quantity=50.0,
                price=1.0)  # fmt: skip
    entries = imp.extract(write(tmp_path, doc(sweep, securities=[cash])), [])
    (t,) = entries  # no price entry for cash either
    assert [p.account for p in t.postings] == ["Assets:Broker:Cash"]


def test_commodity_mapping_and_errors(tmp_path: Path) -> None:
    odd = security(ticker="brk b")
    no_ticker = security("sec-2", None)
    path = write(tmp_path, doc(buy(), securities=[odd]))
    (t,) = txns(PlaidInvestmentImporter(ACCOUNT, ACCT_ID, prices=False).extract(path, []))
    assert t.postings[0].units.currency == "BRK-B"

    path = write(tmp_path, doc(buy(security_id="sec-2"), securities=[no_ticker]))
    with pytest.raises(ValueError, match="sec-2"):
        PlaidInvestmentImporter(ACCOUNT, ACCT_ID).extract(path, [])
    imp = PlaidInvestmentImporter(ACCOUNT, ACCT_ID, commodities={"sec-2": "FUND"})
    assert txns(imp.extract(path, []))[0].postings[0].units.currency == "FUND"


def test_prices_and_no_balance(imp: PlaidInvestmentImporter, tmp_path: Path) -> None:
    unused = security("sec-9", "ZZZ")
    entries = imp.extract(write(tmp_path, doc(buy(), securities=[security(), unused])), [])
    (price,) = [e for e in entries if isinstance(e, data.Price)]
    assert (price.date, price.currency) == (datetime.date(2026, 1, 30), "ABC")
    assert price.amount.number == Decimal("12.5")
    assert not [e for e in entries if isinstance(e, data.Balance)]

    again = imp.extract(write(tmp_path, doc(buy())), [])
    imp.deduplicate(again, entries)
    assert all(DUPLICATE in e.meta for e in again)


def test_ignores_other_accounts(imp: PlaidInvestmentImporter, tmp_path: Path) -> None:
    other = buy("o1", account_id="other")
    entries = imp.extract(write(tmp_path, doc(buy(), other)), [])
    assert [t.meta["plaid_id"] for t in txns(entries)] == ["b1"]
    assert imp.date(write(tmp_path, doc(buy(), other))) == datetime.date(2026, 1, 10)


def test_account_component() -> None:
    assert account_component("non-qualified dividend") == "NonQualifiedDividend"


def test_ignore_meta(tmp_path: Path) -> None:
    imp = PlaidInvestmentImporter(ACCOUNT, ACCT_ID, ignore_meta=["plaid_*type"])
    (t,) = txns(imp.extract(write(tmp_path, doc(buy())), []))
    assert t.meta["plaid_id"] == "b1"
    assert t.meta["plaid_security_id"] == SEC_ID
    assert "plaid_type" not in t.meta and "plaid_subtype" not in t.meta
