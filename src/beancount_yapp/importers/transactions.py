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

from .base import DATETIME, PLAID_ID, PlaidImporter, as_date, as_decimal, item_metadata

#: Transaction fields not copied into metadata: they are the entry's own id,
#: date, narration and amount, always the same, or icons.
EXCLUDED_FIELDS = frozenset(
    {
        "transaction_id",
        "account_id",
        "date",
        "name",
        "amount",
        "iso_currency_code",
        "pending",
        "category",
        "category_id",
        "logo_url",
        "personal_finance_category_icon_url",
    }
)

#: Metadata not set on transactions by default (see ``PlaidImporter.ignored_meta``).
IGNORED_META = frozenset(
    {
        # Who holds the (sub-)account: describes the account, not the
        # transaction, and is free text that varies by institution.
        "plaid_account_owner",
        # The account's balance after the transaction: account state, better
        # checked with balance assertions.
        "plaid_running_balance",
        # The merchant's website: describes the merchant, like the logo.
        "plaid_website",
        # The version of Plaid's category taxonomy, not part of the category.
        "plaid_pf_version",
        # When the purchase was authorized, and the id of the pending
        # transaction Plaid reported before it posted: the importer skips
        # pending transactions and dates entries by the posted date.
        "plaid_authorized_date",
        "plaid_authorized_datetime",
        "plaid_pending_transaction_id",
    }
)

#: Deprecated metadata, set only when its replacement is missing (see
#: ``PlaidImporter.superseded_meta``).
SUPERSEDED_META = {
    # Plaid deprecated transaction_type in favor of payment_channel.
    "plaid_transaction_type": "plaid_payment_channel",
}

CategoryFn = Callable[[str, str], str]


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
    ignored_meta: ClassVar[frozenset[str]] = IGNORED_META
    superseded_meta: ClassVar[Mapping[str, str]] = SUPERSEDED_META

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
        """Posted transactions for this account, oldest first."""
        raw = [
            t
            for f in self.item_fields
            for t in doc.get(f) or []
            if not t.get("pending") and t.get("account_id", self.account_id) == self.account_id
        ]
        return sorted(raw, key=lambda t: str(t.get("datetime") or t["date"]))

    def _transaction(self, t: Mapping[str, Any], filepath: str, lineno: int) -> data.Transaction:
        currency = t.get("iso_currency_code") or self.currency
        # Plaid amounts are positive for money leaving the account.
        number = -as_decimal(t["amount"])
        pfc = t.get("personal_finance_category") or {}

        plaid_meta = {PLAID_ID: str(t["transaction_id"])}
        plaid_meta.update(
            item_metadata(t, exclude=EXCLUDED_FIELDS, rename={"personal_finance_category": "pf"})
        )
        if "plaid_datetime" in plaid_meta:
            plaid_meta[DATETIME] = plaid_meta.pop("plaid_datetime")
        meta = data.new_metadata(filepath, lineno, self.filter_meta(plaid_meta))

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
