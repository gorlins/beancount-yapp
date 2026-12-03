"""beangulp importer for Plaid ``/transactions/get`` and ``/transactions/sync`` files.

Both endpoints return the same transaction objects (``get`` in
``transactions``, ``sync`` in ``added`` / ``modified``), so one importer
handles both.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Mapping
from typing import Any, ClassVar

from beancount.core import data
from beancount.core.amount import Amount

from .base import PLAID_ID, PlaidImporter, as_date, as_decimal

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

CategoryFn = Callable[[str, str], str]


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


class PlaidTransactionImporter(PlaidImporter):
    """Import transactions for one Plaid account from get or sync files.

    Args:
        account: Beancount account the Plaid account maps to.
        account_id: Plaid ``account_id``.
        categorize: If given, called with ``(primary, detailed)`` personal
            finance category codes to produce the account for a balancing second
            posting (e.g. a :class:`~beancount_yapp.categories.CategoryMapper`).
            By default transactions get a single posting, leaving the other side
            to be filled in by hand or a tool such as smart_importer.
        **kwargs: See :class:`~beancount_yapp.importers.base.PlaidImporter`.

    Pending transactions are skipped; Plaid re-issues them with a new id once
    posted. Removed transactions (from ``/transactions/sync``) are ignored.
    """

    item_fields: ClassVar[tuple[str, ...]] = ("transactions", "added", "modified")

    def __init__(
        self,
        account: str,
        account_id: str,
        *,
        categorize: CategoryFn | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(account, account_id, **kwargs)
        self.categorize = categorize

    def item_dates(self, doc: Mapping[str, Any]) -> list[datetime.date]:
        return [as_date(t["date"]) for t in self._raw_transactions(doc)]

    def extract_items(self, doc: Mapping[str, Any], filepath: str) -> data.Entries:
        return [
            self._transaction(t, filepath, i)
            for i, t in enumerate(self._raw_transactions(doc), start=1)
        ]

    def _raw_transactions(self, doc: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        """Posted transactions for this account, oldest first, unique by id."""
        raw = [t for f in self.item_fields for t in doc.get(f) or []]
        unique: dict[str, Mapping[str, Any]] = {}
        for t in raw:
            if t.get("pending") or t.get("account_id", self.account_id) != self.account_id:
                continue
            unique[t["transaction_id"]] = t  # later (modified) wins
        return sorted(unique.values(), key=lambda t: str(t.get("datetime") or t["date"]))

    def _transaction(self, t: Mapping[str, Any], filepath: str, lineno: int) -> data.Transaction:
        currency = t.get("iso_currency_code") or self.currency
        # Plaid amounts are positive for money leaving the account.
        number = -as_decimal(t["amount"])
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

        postings = [
            data.Posting(self.importer_account, Amount(number, currency), None, None, None, None)
        ]
        if self.categorize and pfc.get("primary") and pfc.get("detailed"):
            other = self.categorize(pfc["primary"], pfc["detailed"])
            postings.append(data.Posting(other, Amount(-number, currency), None, None, None, None))

        return data.Transaction(
            meta=meta,
            date=as_date(t["date"]),
            flag=self.flag,
            payee=None,
            narration=str(t.get("name") or ""),
            tags=data.EMPTY_SET,
            links=data.EMPTY_SET,
            postings=postings,
        )
