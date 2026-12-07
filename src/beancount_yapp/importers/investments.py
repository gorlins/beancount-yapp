"""beangulp importer for Plaid ``/investments/transactions/get`` files."""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, ClassVar

from beancount.core import amount as amount_lib
from beancount.core import data
from beancount.core.amount import Amount
from beancount.core.number import MISSING
from beancount.core.position import CostSpec

from .base import PLAID_ID, PlaidImporter, as_date, as_decimal, item_metadata

#: Subtypes of cash received as investment income (Plaid's ``subtype`` values).
INCOME_SUBTYPES = frozenset(
    {
        "dividend",
        "qualified dividend",
        "non-qualified dividend",
        "interest",
        "long-term capital gain",
        "short-term capital gain",
        "unqualified gain",
    }
)

#: Investment transaction fields not copied into metadata: they are the entry's
#: own id, date, narration and postings.
EXCLUDED_FIELDS = frozenset(
    {
        "investment_transaction_id",
        "account_id",
        "date",
        "name",
        "amount",
        "quantity",
        "price",
        "fees",
        "iso_currency_code",
    }
)

#: Plaid transaction types that need review: cost basis or effect is unknown.
REVIEW_TYPES = frozenset({"transfer", "cancel"})

#: An empty cost, ``{}``: reduce lots by the account's booking method.
EMPTY_COST = CostSpec(MISSING, None, MISSING, None, None, False)  # type: ignore[arg-type]

#: Amounts that differ by less than this are considered equal.
TOLERANCE = Decimal("0.005")


def account_component(text: str) -> str:
    """Account component from a Plaid subtype, e.g. ``long-term capital gain``.

    >>> account_component("long-term capital gain")
    'LongTermCapitalGain'
    """
    return "".join(w.capitalize() for w in re.split(r"[^A-Za-z0-9]+", text) if w)


def is_cash(security: Mapping[str, Any] | None) -> bool:
    """Whether Plaid's security is cash itself (e.g. ticker ``CUR:USD``)."""
    if not security:
        return True
    return security.get("type") == "cash" or str(security.get("ticker_symbol")).startswith("CUR:")


class PlaidInvestmentImporter(PlaidImporter):
    """Import investment transactions for one Plaid account.

    Each security is held in its own account, at cost; cash in another. The
    account names are templates filled in with ``account`` (this importer's
    account), ``symbol`` (the security's commodity, or the currency for
    transactions without a security) and ``subtype`` (Plaid's subtype as an
    account component, e.g. ``QualifiedDividend``).

    Args:
        account: Beancount parent account for the Plaid account.
        account_id: Plaid ``account_id``.
        security_account: Account holding each security.
        cash_account: Account holding cash.
        income_account: Account for dividends, interest and capital gain
            distributions (:data:`INCOME_SUBTYPES`).
        fees_account: Account for ``fee`` transactions and buy / sell fees.
        gains_account: Account for realized gains on sales; its amount is
            left for beancount to fill in from the booked cost.
        transfer_account: Other side of deposits, withdrawals and other cash
            or security movements. By default they get no second posting.
        commodities: Commodity names by Plaid ``security_id`` or ticker, for
            securities whose ticker isn't a valid commodity or is missing.
        prices: Whether to emit ``price`` entries from each security's
            ``close_price``.
        **kwargs: See :class:`~beancount_yapp.importers.base.PlaidImporter`.

    Buys are held at Plaid's ``price``, or at their total cost when that
    doesn't add up to the ``amount``; sales reduce lots with an empty cost
    (``{}``), so beancount books them by the account's booking method.
    ``transfer`` and ``cancel`` transactions are flagged ``!`` for review.
    Investment accounts get no balance assertion: Plaid's balance is the
    account's total value, not its cash.
    """

    item_fields: ClassVar[tuple[str, ...]] = ("investment_transactions",)

    def __init__(
        self,
        account: str,
        account_id: str,
        *,
        security_account: str = "{account}:{symbol}",
        cash_account: str = "{account}:Cash",
        income_account: str = "Income:Investments:{subtype}",
        fees_account: str = "Expenses:Investments:Fees",
        gains_account: str = "Income:Investments:Gains",
        transfer_account: str | None = None,
        commodities: Mapping[str, str] | None = None,
        prices: bool = True,
        **kwargs: Any,
    ) -> None:
        super().__init__(account, account_id, **kwargs)
        self.security_account = security_account
        self.cash_account = cash_account
        self.income_account = income_account
        self.fees_account = fees_account
        self.gains_account = gains_account
        self.transfer_account = transfer_account
        self.commodities = dict(commodities or {})
        self.prices = prices

    # --- PlaidImporter hooks --------------------------------------------------

    def item_dates(self, doc: Mapping[str, Any]) -> list[datetime.date]:
        return [as_date(t["date"]) for t in self._raw_transactions(doc)]

    def extract_items(self, doc: Mapping[str, Any], filepath: str) -> data.Entries:
        securities = {s["security_id"]: s for s in doc.get("securities") or []}
        raw = self._raw_transactions(doc)
        entries: data.Entries = [
            self._transaction(t, securities.get(t.get("security_id") or ""), filepath, i)
            for i, t in enumerate(raw, start=1)
        ]
        if self.prices:
            held = {t.get("security_id") for t in raw}
            for sid, security in sorted(securities.items()):
                price = self._price(security, filepath) if sid in held else None
                if price is not None:
                    entries.append(price)
        return entries

    def balance_entry(self, doc: Mapping[str, Any], filepath: str) -> data.Balance | None:
        return None

    # --- overridable ------------------------------------------------------------

    def commodity(self, security: Mapping[str, Any]) -> str:
        """Beancount commodity for a Plaid security.

        Uses :attr:`commodities` (by ``security_id``, then ticker), else the
        upper-cased ticker. Raises :class:`ValueError` if neither gives a
        valid commodity name.
        """
        ticker = security.get("ticker_symbol") or ""
        name = self.commodities.get(security["security_id"]) or self.commodities.get(ticker)
        if name is None:
            name = re.sub(r"[^A-Z0-9'._-]", "-", ticker.upper())
        if not re.fullmatch(amount_lib.CURRENCY_RE, name):
            raise ValueError(
                f"no commodity for security {security.get('name')!r} "
                f"(security_id {security['security_id']!r}, ticker {ticker!r}); "
                "add it to `commodities`"
            )
        return name

    def other_account(self, t: Mapping[str, Any], fields: Mapping[str, str]) -> str | None:
        """Account balancing the cash of a transaction other than a buy or sell.

        ``fields`` holds the template fields (``account``, ``symbol``,
        ``subtype``). Returns ``None`` to leave the transaction with no
        balancing posting.
        """
        if t.get("subtype") in INCOME_SUBTYPES:
            return self.income_account.format(**fields)
        if t.get("type") == "fee":
            return self.fees_account.format(**fields)
        return self.transfer_account.format(**fields) if self.transfer_account else None

    # --- internals ----------------------------------------------------------------

    def _raw_transactions(self, doc: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        """This account's investment transactions, oldest first."""
        raw = [
            t
            for t in doc.get("investment_transactions") or []
            if t.get("account_id", self.account_id) == self.account_id
        ]
        return sorted(raw, key=lambda t: (str(t["date"]), str(t.get("transaction_datetime") or "")))

    def _transaction(
        self,
        t: Mapping[str, Any],
        security: Mapping[str, Any] | None,
        filepath: str,
        lineno: int,
    ) -> data.Transaction:
        currency = t.get("iso_currency_code") or self.currency
        type_ = t.get("type") or ""
        cash_amount = as_decimal(t.get("amount") or 0)  # positive: cash leaves the account
        fees = as_decimal(t.get("fees") or 0)
        quantity = as_decimal(t.get("quantity") or 0)
        price = as_decimal(t.get("price") or 0)
        holds_security = not is_cash(security) and quantity != 0
        symbol = self.commodity(security) if security and not is_cash(security) else currency
        fields = {
            "account": self.importer_account,
            "symbol": symbol,
            "subtype": account_component(t.get("subtype") or type_),
        }

        def posting(account: str, units: Amount | None, **kw: Any) -> data.Posting:
            return data.Posting(account, units, kw.get("cost"), kw.get("price"), None, None)

        postings = []
        if holds_security:
            units = Amount(quantity, symbol)
            if quantity > 0:
                cost = CostSpec(price, None, currency, None, None, False)
                if type_ == "buy" and abs(quantity * price + fees - cash_amount) > TOLERANCE:
                    cost = CostSpec(None, cash_amount - fees, currency, None, None, False)
                postings.append(posting(self.security_account.format(**fields), units, cost=cost))
            else:
                postings.append(
                    posting(
                        self.security_account.format(**fields),
                        units,
                        cost=EMPTY_COST,
                        price=Amount(price, currency) if price else None,
                    )
                )
        if cash_amount:
            postings.append(
                posting(self.cash_account.format(**fields), Amount(-cash_amount, currency))
            )
        if type_ in ("buy", "sell"):
            if fees:
                postings.append(posting(self.fees_account.format(**fields), Amount(fees, currency)))
            if holds_security and quantity < 0:
                postings.append(posting(self.gains_account.format(**fields), None))
        elif cash_amount:
            other = self.other_account(t, fields)
            if other:
                postings.append(posting(other, Amount(cash_amount, currency)))

        plaid_meta = {PLAID_ID: str(t["investment_transaction_id"])}
        plaid_meta.update(item_metadata(t, exclude=EXCLUDED_FIELDS))
        meta = data.new_metadata(filepath, lineno, self.filter_meta(plaid_meta))

        return data.Transaction(
            meta=meta,
            date=as_date(t["date"]),
            flag="!" if type_ in REVIEW_TYPES else self.flag,
            payee=None,
            narration=str(t.get("name") or ""),
            tags=data.EMPTY_SET,
            links=data.EMPTY_SET,
            postings=postings,
        )

    def _price(self, security: Mapping[str, Any], filepath: str) -> data.Price | None:
        close, as_of = security.get("close_price"), security.get("close_price_as_of")
        if is_cash(security) or close is None or not as_of:
            return None
        currency = security.get("iso_currency_code") or self.currency
        return data.Price(
            meta=data.new_metadata(filepath, 0),
            date=as_date(as_of),
            currency=self.commodity(security),
            amount=Amount(as_decimal(close), currency),
        )
