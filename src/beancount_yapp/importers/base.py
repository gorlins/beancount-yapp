"""Common logic for beangulp importers of Plaid JSON files.

Files are the per-account, per-page responses written by ``yapp download``
(see :mod:`beancount_yapp.export`). Each importer handles exactly one Plaid
account, so no file is claimed by two importers.
"""

from __future__ import annotations

import abc
import datetime
import json
import os
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, ClassVar

from beancount.core import data
from beancount.core.amount import Amount
from beancount.core.number import D
from beangulp import importer
from beangulp.extract import DUPLICATE

#: Metadata key holding Plaid's transaction id; used for deduplication.
PLAID_ID = "plaid_id"

#: Account types whose positive Plaid balance is money owed.
LIABILITY_TYPES = frozenset({"credit", "loan"})


def load_json(filepath: str | os.PathLike[str]) -> Any:
    with open(filepath, encoding="utf-8") as f:
        return json.load(f)


def as_date(value: Any) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return datetime.date.fromisoformat(str(value)[:10])


def as_decimal(value: Any) -> Decimal:
    return D(str(value))


def file_account_id(doc: Mapping[str, Any]) -> str | None:
    """The Plaid account a downloaded file belongs to.

    Uses the top-level ``account_id`` written by ``yapp download``; for older
    files without it, falls back to the only entry in ``accounts``.
    """
    if "account_id" in doc:
        return str(doc["account_id"])
    accounts = doc.get("accounts") or []
    return str(accounts[0]["account_id"]) if len(accounts) == 1 else None


class PlaidImporter(importer.Importer, abc.ABC):  # type: ignore[misc]  # beangulp is untyped
    """Base importer for one Plaid account.

    Subclasses set :attr:`item_fields` (the response keys holding the items
    they import) and implement :meth:`item_dates` and :meth:`extract_items`.

    Args:
        account: Beancount account the file's Plaid account maps to.
        account_id: Plaid ``account_id``.
        currency: Fallback currency when Plaid gives no ``iso_currency_code``.
        flag: Flag for imported transactions.
        balance: Whether to emit a ``balance`` assertion from the account's
            current balance.
    """

    #: Top-level response keys holding this importer's items; a file is only
    #: identified if it has at least one of them.
    item_fields: ClassVar[tuple[str, ...]] = ()

    def __init__(
        self,
        account: str,
        account_id: str,
        *,
        currency: str = "USD",
        flag: str = "*",
        balance: bool = True,
    ) -> None:
        self.importer_account = account
        self.account_id = account_id
        self.currency = currency
        self.flag = flag
        self.balance = balance

    @property
    def name(self) -> str:
        return f"{super().name}:{self.importer_account}"

    # --- hooks for subclasses -------------------------------------------------

    @abc.abstractmethod
    def item_dates(self, doc: Mapping[str, Any]) -> list[datetime.date]:
        """Dates of the items this importer would extract from ``doc``."""

    @abc.abstractmethod
    def extract_items(self, doc: Mapping[str, Any], filepath: str) -> data.Entries:
        """Directives for the items in ``doc`` (balance assertions are added separately)."""

    # --- beangulp interface ---------------------------------------------------

    def identify(self, filepath: str) -> bool:
        if not filepath.lower().endswith(".json"):
            return False
        try:
            doc = load_json(filepath)
        except (OSError, ValueError):
            return False
        return (
            isinstance(doc, dict)
            and any(f in doc for f in self.item_fields)
            and file_account_id(doc) == self.account_id
        )

    def account(self, filepath: str) -> str:
        return self.importer_account

    def date(self, filepath: str) -> datetime.date | None:
        dates = self.item_dates(load_json(filepath))
        return max(dates) if dates else None

    def extract(self, filepath: str, existing: data.Entries) -> data.Entries:
        doc = load_json(filepath)
        entries = self.extract_items(doc, filepath)
        if self.balance:
            bal = self.balance_entry(doc, filepath)
            if bal is not None:
                entries.append(bal)
        return entries

    def deduplicate(self, entries: data.Entries, existing: data.Entries) -> None:
        """Mark duplicates exactly where possible, then apply beangulp's heuristic.

        * Transactions match on ``plaid_id`` metadata, which catches re-downloads
          and overlapping date ranges.
        * Balance assertions match on account and date, since every page of a
          download (and every download that day) carries the same balance.
        """
        by_id: dict[str, data.Directive] = {}
        balances: dict[tuple[str, datetime.date], data.Directive] = {}
        for e in existing:
            if isinstance(e, data.Transaction) and e.meta and PLAID_ID in e.meta:
                by_id[e.meta[PLAID_ID]] = e
            elif isinstance(e, data.Balance):
                balances[(e.account, e.date)] = e

        remaining = []
        for entry in entries:
            if isinstance(entry, data.Balance):
                target = balances.get((entry.account, entry.date))
            else:
                plaid_id = (entry.meta or {}).get(PLAID_ID)
                target = by_id.get(plaid_id) if plaid_id else None
            if target is not None:
                entry.meta[DUPLICATE] = target
            else:
                remaining.append(entry)
        super().deduplicate(remaining, existing)

    # --- shared helpers -------------------------------------------------------

    def account_data(self, doc: Mapping[str, Any]) -> Mapping[str, Any] | None:
        """This importer's entry in the response's ``accounts`` list."""
        for acct in doc.get("accounts") or []:
            if acct.get("account_id") == self.account_id:
                return acct  # type: ignore[no-any-return]
        return None

    def balance_entry(self, doc: Mapping[str, Any], filepath: str) -> data.Balance | None:
        """Balance assertion from the account's ``current`` balance.

        Dated by the balance's ``last_updated_datetime`` if Plaid gives one,
        else the file's ``response_time``. Liability balances are negated.
        """
        acct = self.account_data(doc)
        if acct is None:
            return None
        balances = acct.get("balances") or {}
        current = balances.get("current")
        as_of = balances.get("last_updated_datetime") or doc.get("response_time")
        if current is None or not as_of:
            return None
        as_of_dt = datetime.datetime.fromisoformat(str(as_of))
        number = as_decimal(current)
        if acct.get("type") in LIABILITY_TYPES:
            number = -number
        currency = balances.get("iso_currency_code") or self.currency
        return data.Balance(
            meta=data.new_metadata(filepath, 0, {"plaid_as_of": as_of_dt.isoformat()}),
            date=as_of_dt.date(),
            account=self.importer_account,
            amount=Amount(number, currency),
            tolerance=None,
            diff_amount=None,
        )
