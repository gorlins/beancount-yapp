"""beangulp importer for Plaid transaction JSON files.

Reads the raw JSON response of ``/transactions/get`` (``transactions``) or
``/transactions/sync`` (``added`` / ``modified``) for one Plaid Item, as saved
by ``yapp download``. Files may cover several accounts; each Plaid
``account_id`` is mapped to a beancount account.
"""

from __future__ import annotations

import datetime
import functools
import json
import os
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any

from beancount.core import data
from beancount.core.amount import Amount
from beancount.core.number import D
from beangulp import importer
from beangulp.extract import DUPLICATE

#: Metadata key holding Plaid's transaction id; used for deduplication.
PLAID_ID = "plaid_id"

#: Location fields copied into transaction metadata.
LOCATION_FIELDS = (
    "address",
    "city",
    "region",
    "postal_code",
    "country",
    "lat",
    "lon",
    "store_number",
)

#: Account types whose positive Plaid balance is money owed.
LIABILITY_TYPES = frozenset({"credit", "loan"})

CategoryFn = Callable[[str, str], str]


@functools.lru_cache(maxsize=64)
def _load_json(path: str, mtime_ns: int) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_json(filepath: str | os.PathLike[str]) -> Any:
    """Parse a JSON file, caching by path and modification time."""
    path = os.fspath(filepath)
    return _load_json(path, os.stat(path).st_mtime_ns)


def plaid_payee(transaction: Mapping[str, Any]) -> str | None:
    """Best-guess payee: the merchant name, else the last counterparty's name."""
    merchant = transaction.get("merchant_name")
    if merchant:
        return str(merchant)
    counterparties = transaction.get("counterparties") or []
    if counterparties:
        name = counterparties[-1].get("name")
        return str(name) if name else None
    return None


def _as_date(value: Any) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return datetime.date.fromisoformat(str(value)[:10])


def _amount(value: Any) -> Decimal:
    return D(str(value))


class TransactionsImporter(importer.Importer):  # type: ignore[misc]  # beangulp is untyped
    """Import Plaid transactions for the accounts of one Plaid Item.

    Args:
        accounts: Plaid ``account_id`` -> beancount account. Transactions for
            accounts not listed are skipped. A file is identified if it holds
            any listed account, so give each file's accounts to one importer.
        archive_account: Account used to file documents; defaults to the first
            of ``accounts``.
        currency: Fallback currency when Plaid gives no ``iso_currency_code``.
        flag: Flag for imported transactions.
        categorize: If given, called with ``(primary, detailed)`` personal
            finance category codes to produce the account for a balancing second
            posting (e.g. a :class:`~beancount_yapp.categories.CategoryMapper`).
            By default transactions get a single posting, leaving the other side
            to be filled in by hand or a tool such as smart_importer.
        balance: Whether to emit a ``balance`` assertion per account from its
            current balance.

    Pending transactions are skipped; Plaid re-issues them with a new id once
    posted. Removed transactions (from ``/transactions/sync``) are ignored.
    """

    def __init__(
        self,
        accounts: Mapping[str, str],
        *,
        archive_account: str | None = None,
        currency: str = "USD",
        flag: str = "*",
        categorize: CategoryFn | None = None,
        balance: bool = True,
    ) -> None:
        if not accounts:
            raise ValueError("accounts must map at least one Plaid account_id")
        self.accounts = dict(accounts)
        self.archive_account = archive_account or next(iter(self.accounts.values()))
        self.currency = currency
        self.flag = flag
        self.categorize = categorize
        self.balance = balance

    @property
    def name(self) -> str:
        return f"{super().name}:{self.archive_account}"

    # --- beangulp interface -------------------------------------------------

    def identify(self, filepath: str) -> bool:
        if not filepath.lower().endswith(".json"):
            return False
        try:
            doc = load_json(filepath)
            return (
                isinstance(doc, dict)
                and "investment_transactions" not in doc
                and ("transactions" in doc or "added" in doc)
                and any(a["account_id"] in self.accounts for a in doc["accounts"])
            )
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def account(self, filepath: str) -> str:
        return self.archive_account

    def date(self, filepath: str) -> datetime.date | None:
        doc = load_json(filepath)
        dates = [_as_date(t["date"]) for t in self._raw_transactions(doc)]
        return max(dates) if dates else None

    def extract(self, filepath: str, existing: data.Entries) -> data.Entries:
        doc = load_json(filepath)
        entries: data.Entries = [
            self._transaction(t, filepath, i)
            for i, t in enumerate(self._raw_transactions(doc), start=1)
        ]
        if self.balance:
            for acct in doc["accounts"]:
                bal = self._balance(doc, acct, filepath)
                if bal is not None:
                    entries.append(bal)
        return entries

    def deduplicate(self, entries: data.Entries, existing: data.Entries) -> None:
        """Mark entries whose ``plaid_id`` already exists, then apply beangulp's heuristic.

        Matching on the Plaid id catches re-downloads and overlapping date
        ranges exactly; the heuristic still catches hand-entered duplicates.
        """
        by_id = {
            e.meta[PLAID_ID]: e
            for e in existing
            if isinstance(e, data.Transaction) and e.meta and PLAID_ID in e.meta
        }
        remaining = []
        for entry in entries:
            target = by_id.get(entry.meta.get(PLAID_ID)) if entry.meta else None
            if target is not None:
                entry.meta[DUPLICATE] = target
            else:
                remaining.append(entry)
        super().deduplicate(remaining, existing)

    # --- helpers ------------------------------------------------------------

    def _raw_transactions(self, doc: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        """Posted transactions for mapped accounts, oldest first, unique by id."""
        if "transactions" in doc:
            raw = list(doc["transactions"])
        else:
            raw = list(doc.get("added", [])) + list(doc.get("modified", []))
        unique: dict[str, Mapping[str, Any]] = {}
        for t in raw:
            if t.get("pending") or t.get("account_id") not in self.accounts:
                continue
            unique[t["transaction_id"]] = t  # later (modified) wins
        return sorted(unique.values(), key=lambda t: str(t.get("datetime") or t["date"]))

    def _transaction(self, t: Mapping[str, Any], filepath: str, lineno: int) -> data.Transaction:
        currency = t.get("iso_currency_code") or self.currency
        # Plaid amounts are positive for money leaving the account.
        number = -_amount(t["amount"])
        pfc = t.get("personal_finance_category") or {}

        meta = data.new_metadata(filepath, lineno)
        for key, value in {
            PLAID_ID: t["transaction_id"],
            "plaid_payee": plaid_payee(t),
            "plaid_pf_primary": pfc.get("primary"),
            "plaid_pf_detailed": pfc.get("detailed"),
            "datetime": t.get("datetime"),
        }.items():
            if value:
                meta[key] = str(value)
        location = t.get("location") or {}
        for key in LOCATION_FIELDS:
            value = location.get(key)
            if value not in (None, ""):
                meta[key] = str(value)

        account = self.accounts[t["account_id"]]
        postings = [data.Posting(account, Amount(number, currency), None, None, None, None)]
        if self.categorize and pfc.get("primary") and pfc.get("detailed"):
            other = self.categorize(pfc["primary"], pfc["detailed"])
            postings.append(data.Posting(other, Amount(-number, currency), None, None, None, None))

        return data.Transaction(
            meta=meta,
            date=_as_date(t["date"]),
            flag=self.flag,
            payee=None,
            narration=str(t.get("name") or ""),
            tags=data.EMPTY_SET,
            links=data.EMPTY_SET,
            postings=postings,
        )

    def _balance(
        self, doc: Mapping[str, Any], acct: Mapping[str, Any], filepath: str
    ) -> data.Balance | None:
        account = self.accounts.get(acct["account_id"])
        if account is None:
            return None
        balances = acct.get("balances") or {}
        current = balances.get("current")
        as_of = balances.get("last_updated_datetime") or doc.get("response_time")
        if current is None or not as_of:
            return None
        as_of_dt = datetime.datetime.fromisoformat(str(as_of))
        number = _amount(current)
        if acct.get("type") in LIABILITY_TYPES:
            number = -number
        currency = balances.get("iso_currency_code") or self.currency
        meta = data.new_metadata(filepath, 0, {"plaid_as_of": as_of_dt.isoformat()})
        return data.Balance(
            meta=meta,
            date=as_of_dt.date(),
            account=account,
            amount=Amount(number, currency),
            tolerance=None,
            diff_amount=None,
        )
