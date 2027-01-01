"""Common logic for beangulp importers of Plaid JSON files.

Files are the per-account, per-page responses written by ``yapp download``
(see :mod:`beancount_yapp.export`). Each importer handles exactly one Plaid
account, so no file is claimed by two importers.
"""

from __future__ import annotations

import abc
import datetime
import fnmatch
import json
import os
from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import Any, ClassVar

from beancount.core import data
from beancount.core.amount import Amount
from beancount.core.number import D
from beangulp import importer
from beangulp.extract import DUPLICATE

#: Metadata key holding Plaid's transaction id; used for deduplication.
PLAID_ID = "plaid_id"

#: Metadata key holding when Plaid last updated a balance; used for deduplication.
PLAID_AS_OF = "plaid_as_of"

#: Metadata key holding a balance as Plaid reported it (with the ledger's sign);
#: the ``intraday_balances`` plugin computes the asserted amount from it.
PLAID_REPORTED_BALANCE = "plaid_reported_balance"

#: Metadata key holding when a transaction posted. Unlike the other keys it has
#: no ``plaid_`` prefix: it is a common key for a transaction's time, not a
#: Plaid field.
DATETIME = "datetime"

#: Prefix of the metadata keys the importers set (except :data:`DATETIME`).
META_PREFIX = "plaid_"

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


def item_metadata(
    item: Mapping[str, Any],
    *,
    exclude: frozenset[str] = frozenset(),
    rename: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Non-empty fields of a Plaid item as ``plaid_``-prefixed metadata.

    Nested objects are flattened, joining keys with ``_`` (e.g.
    ``location.city`` becomes ``plaid_location_city``); ``rename`` shortens a
    nested object's name (``{"personal_finance_category": "pf"}`` gives
    ``plaid_pf_primary``). Lists and the top-level fields in ``exclude``
    (those already in the entry itself) are skipped. Values are strings, so
    numbers such as coordinates print exactly as Plaid sent them.
    """
    rename = rename or {}
    meta: dict[str, str] = {}

    def add(prefix: str, obj: Mapping[str, Any]) -> None:
        for key, value in obj.items():
            if isinstance(value, Mapping):
                add(f"{prefix}{rename.get(key, key)}_", value)
            elif value is not None and value != "" and not isinstance(value, list):
                meta[prefix + key] = str(value)

    add(META_PREFIX, {k: v for k, v in item.items() if k not in exclude})
    return dict(sorted(meta.items()))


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
        tz: Time zone for dating balance assertions; defaults to the system's
            local time zone.
        ignore_meta: Extra metadata keys not to set on imported transactions,
            on top of :attr:`ignored_meta`. Keys are as they appear in the
            ledger and may be glob patterns, e.g. ``plaid_location_*``.
            ``plaid_id`` is always set, since deduplication relies on it.
    """

    #: Metadata keys (or glob patterns) never set on imported transactions:
    #: fields that describe the account or Plaid itself rather than the
    #: transaction, or that repeat other metadata. Override in a subclass to
    #: change the defaults; pass ``ignore_meta`` to add to them.
    ignored_meta: ClassVar[frozenset[str]] = frozenset()

    #: Deprecated metadata keys mapped to the keys replacing them: a deprecated
    #: key is left out only when its replacement is set, so files from before
    #: the replacement existed keep the information.
    superseded_meta: ClassVar[Mapping[str, str]] = {}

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
        tz: datetime.tzinfo | None = None,
        ignore_meta: Iterable[str] = (),
    ) -> None:
        self.importer_account = account
        self.account_id = account_id
        self.currency = currency
        self.flag = flag
        self.balance = balance
        self.tz = tz
        self.ignore_meta = tuple(ignore_meta)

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
            and doc.get("account_id") == self.account_id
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
          and overlapping date ranges. A transaction with a ``plaid_id`` is never
          matched by the heuristic to one that has a different ``plaid_id``: Plaid
          says they are different transactions, however alike they look (say,
          two similar purchases at the same shop a day or two apart). The
          heuristic still matches it to entries without one, such as those
          imported from a CSV statement.
        * Balance assertions match on account and date, since every page of a
          download (and every download that day) carries the same balance, or
          on account and ``plaid_as_of``, so an assertion whose date was edited
          by hand is not imported again at its original date.
        * Prices match on commodity, date and quote currency.
        """
        by_id: dict[str, data.Directive] = {}
        balances: dict[tuple[str, object], data.Directive] = {}
        prices: dict[tuple[str, datetime.date, str], data.Directive] = {}
        for e in existing:
            if isinstance(e, data.Transaction) and e.meta and PLAID_ID in e.meta:
                by_id[e.meta[PLAID_ID]] = e
            elif isinstance(e, data.Balance):
                balances[(e.account, e.date)] = e
                if e.meta and PLAID_AS_OF in e.meta:
                    balances[(e.account, str(e.meta[PLAID_AS_OF]))] = e
            elif isinstance(e, data.Price):
                prices[(e.currency, e.date, e.amount.currency)] = e

        remaining = []
        for entry in entries:
            if isinstance(entry, data.Balance):
                as_of = (entry.meta or {}).get(PLAID_AS_OF)
                target = balances.get((entry.account, entry.date)) or (
                    balances.get((entry.account, str(as_of))) if as_of else None
                )
            elif isinstance(entry, data.Price):
                target = prices.get((entry.currency, entry.date, entry.amount.currency))
            else:
                plaid_id = (entry.meta or {}).get(PLAID_ID)
                target = by_id.get(plaid_id) if plaid_id else None
            if target is not None:
                entry.meta[DUPLICATE] = target
            else:
                remaining.append(entry)
        # Any existing plaid_id left to match differs from the new entry's own.
        with_id = [e for e in remaining if (e.meta or {}).get(PLAID_ID)]
        without_id = [e for e in remaining if not (e.meta or {}).get(PLAID_ID)]
        if with_id:
            unidentified = [
                e
                for e in existing
                if not (isinstance(e, data.Transaction) and e.meta and PLAID_ID in e.meta)
            ]
            super().deduplicate(with_id, unidentified)
        if without_id:
            super().deduplicate(without_id, existing)

    # --- shared helpers -------------------------------------------------------

    def is_ignored_meta(self, key: str) -> bool:
        """Whether metadata ``key`` is in :attr:`ignored_meta` or ``ignore_meta``."""
        if key == PLAID_ID:
            return False
        return any(
            fnmatch.fnmatchcase(key, pattern) for pattern in (*self.ignored_meta, *self.ignore_meta)
        )

    def filter_meta(self, meta: Mapping[str, Any]) -> dict[str, Any]:
        """``meta`` without the keys :meth:`is_ignored_meta` rejects, and without
        keys in :attr:`superseded_meta` whose replacement is set."""
        return {
            k: v
            for k, v in meta.items()
            if not self.is_ignored_meta(k) and self.superseded_meta.get(k) not in meta
        }

    def account_data(self, doc: Mapping[str, Any]) -> Mapping[str, Any] | None:
        """This importer's entry in the response's ``accounts`` list."""
        for acct in doc.get("accounts") or []:
            if acct.get("account_id") == self.account_id:
                return acct  # type: ignore[no-any-return]
        return None

    def balance_date(self, as_of: datetime.datetime) -> datetime.date:
        """Date for a balance assertion of a balance Plaid reported at ``as_of``.

        Beancount checks a balance at the *start* of its date, so this is the
        day after ``as_of`` (in :attr:`tz`). That is only right if the balance
        includes everything dated up to ``as_of``; a balance taken mid-day may
        not include that day's transactions, which the
        :mod:`beancount_yapp.plugins.intraday_balances` plugin corrects for those with
        a time. Override to choose differently,
        or edit the assertion's date in the ledger: ``plaid_as_of`` keeps it
        from being imported again.
        """
        return as_of.astimezone(self.tz).date() + datetime.timedelta(days=1)

    def balance_entry(self, doc: Mapping[str, Any], filepath: str) -> data.Balance | None:
        """Balance assertion from the account's ``current`` balance.

        Plaid's balance is as of its ``last_updated_datetime`` if given, else
        the file's ``response_time``; :meth:`balance_date` dates the assertion.
        Liability balances are negated.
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
            meta=data.new_metadata(
                filepath,
                0,
                {PLAID_AS_OF: as_of_dt.isoformat(), PLAID_REPORTED_BALANCE: number},
            ),
            date=self.balance_date(as_of_dt),
            account=self.importer_account,
            amount=Amount(number, currency),
            tolerance=None,
            diff_amount=None,
        )
