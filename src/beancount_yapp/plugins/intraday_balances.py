"""Beancount plugin correcting Plaid balances that were taken mid-day.

Plaid reports a balance as of some moment, but beancount checks balances at the
start of a day. The importers therefore date a balance the day after it was
taken, which is only right if nothing else posts that day. This plugin adds the
transactions that posted after the balance was taken, but are dated before the
assertion, to the asserted amount::

    plugin "beancount_yapp.plugins.intraday_balances"

The importers record the balance Plaid reported in ``plaid_reported_balance``
metadata. The asserted amount is computed from that each time, never from an
amount that may already be adjusted, so it is safe to run the plugin on its own
output. Balances imported without that metadata get it from their amount.

Only transactions with a time (``plaid_datetime``) can be placed before or after
a balance; all others are taken to be included in it.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from beancount.core import account, data
from beancount.core.amount import Amount

from beancount_yapp.importers.base import PLAID_AS_OF, PLAID_REPORTED_BALANCE

__plugins__ = ("adjust_balances",)

#: Metadata key holding when a transaction posted.
PLAID_DATETIME = "plaid_datetime"

ONE_DAY = datetime.timedelta(days=1)


def _instant(meta: Mapping[str, Any] | None, key: str) -> datetime.datetime | None:
    """The time in metadata ``key``, or None if missing or not an exact instant."""
    try:
        value = datetime.datetime.fromisoformat(str((meta or {}).get(key)))
    except ValueError:
        return None
    return value if value.tzinfo is not None else None


def _posted_at(txn: data.Transaction) -> datetime.datetime | None:
    """When ``txn`` posted, or None if unknown.

    Some institutions fill in midnight when they only know the date.
    """
    posted = _instant(txn.meta, PLAID_DATETIME)
    return None if posted is None or posted.time() == datetime.time() else posted


def adjust_balances(
    entries: data.Entries, options_map: Mapping[str, Any]
) -> tuple[data.Entries, list[Any]]:
    """Set each Plaid balance to the reported one plus transactions posted after it."""
    timed: dict[datetime.date, list[tuple[datetime.datetime, data.Transaction]]] = defaultdict(list)
    for entry in entries:
        if isinstance(entry, data.Transaction) and (posted := _posted_at(entry)):
            timed[entry.date].append((posted, entry))

    def adjusted(balance: data.Balance) -> data.Balance:
        as_of = _instant(balance.meta, PLAID_AS_OF)
        reported = balance.meta.get(PLAID_REPORTED_BALANCE, balance.amount.number)
        currency = balance.amount.currency
        if as_of is None or not isinstance(reported, Decimal):
            return balance
        includes = account.parent_matcher(balance.account)  # as beancount's own check
        late = Decimal(0)
        # The transaction's local date can be a day before the date in as_of's zone.
        date = as_of.date() - ONE_DAY
        while date < balance.date:
            for posted, txn in timed.get(date, ()):
                if posted > as_of:
                    late += sum(
                        p.units.number
                        for p in txn.postings
                        if p.units
                        and p.units.number
                        and p.units.currency == currency
                        and includes(p.account)
                    )
            date += ONE_DAY
        return balance._replace(
            meta={**balance.meta, PLAID_REPORTED_BALANCE: reported},
            amount=Amount(reported + late, currency),
        )

    return [adjusted(e) if isinstance(e, data.Balance) else e for e in entries], []
