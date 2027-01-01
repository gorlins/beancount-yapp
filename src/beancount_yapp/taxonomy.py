"""Open entries for every account Plaid's personal finance categories map to.

Plaid publishes its personal finance category (PFC) taxonomy as a CSV
(https://plaid.com/documents/pfc-taxonomy-all.csv). :func:`read_taxonomy` reads
it, downloading it from there by default, and :func:`open_entries` turns it
into one ``open`` directive per account a
:class:`~beancount_yapp.categories.CategoryMapper` produces, with Plaid's
description and icon as metadata, so a ledger can declare every category
account up front.
"""

from __future__ import annotations

import csv
import datetime
import io
import os
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TextIO

from beancount.core import data

from .categories import CategoryMapper

#: Where Plaid publishes the taxonomy CSV that :func:`read_taxonomy` reads.
TAXONOMY_URL = "https://plaid.com/documents/pfc-taxonomy-all.csv"

#: Seconds to wait for Plaid's server when downloading the taxonomy.
DOWNLOAD_TIMEOUT = 30

#: Plaid's icon for a primary category, by primary code.
ICON_URL = "https://plaid-category-icons.plaid.com/PFC_{primary}.png"

# Column headers in Plaid's CSV.
PRIMARY = "PFCv2 Primary"
DETAILED = "PFCv2 Detailed"
DESCRIPTION = "PFCv2 Description"
V1_DETAILED = "PFCv1 Detailed"


@dataclass(frozen=True)
class TaxonomyRow:
    """One detailed category of Plaid's PFC taxonomy."""

    primary: str
    detailed: str
    description: str
    #: The PFCv1 detailed code this category corresponds to ("" if none).
    v1_detailed: str = ""


def read_taxonomy(source: str | os.PathLike[str] | TextIO = TAXONOMY_URL) -> list[TaxonomyRow]:
    """Read Plaid's PFC taxonomy CSV from a URL, a path, or a text stream.

    By default it is downloaded from :data:`TAXONOMY_URL`. Rows are returned as
    they are, notes included; :func:`open_entries` skips rows without a
    description.
    """
    if isinstance(source, str) and source.startswith(("https://", "http://")):
        with urllib.request.urlopen(source, timeout=DOWNLOAD_TIMEOUT) as response:
            text = response.read().decode("utf-8-sig")
        return read_taxonomy(io.StringIO(text, newline=""))
    if isinstance(source, str | os.PathLike):
        with open(source, newline="", encoding="utf-8-sig") as f:
            return read_taxonomy(f)
    return [
        TaxonomyRow(
            primary=(row.get(PRIMARY) or "").strip(),
            detailed=(row.get(DETAILED) or "").strip(),
            description=(row.get(DESCRIPTION) or "").strip(),
            v1_detailed=(row.get(V1_DETAILED) or "").strip(),
        )
        for row in csv.DictReader(source)
    ]


def open_entries(
    rows: Iterable[TaxonomyRow],
    mapper: Callable[[str, str], str] | None = None,
    *,
    date: datetime.date = datetime.date(2000, 1, 1),
    include_transfers: bool = False,
) -> list[data.Open]:
    """One ``open`` directive per account the taxonomy maps to, sorted by account.

    Args:
        rows: The taxonomy, e.g. from :func:`read_taxonomy`.
        mapper: Maps ``(primary, detailed)`` to an account; a default
            :class:`~beancount_yapp.categories.CategoryMapper` if omitted.
        date: Date of every directive.
        include_transfers: Also open the ``TRANSFER_IN`` / ``TRANSFER_OUT``
            accounts, which are usually clearing accounts kept elsewhere.

    Rows without a description (such as the note at the top of Plaid's CSV) are
    skipped. Each directive carries ``plaid_pfc`` (the detailed code),
    ``plaid_pfc_description``, ``plaid_pfc_icon``, and ``plaid_pfc_v1`` when the
    PFCv1 code differs. A combined PFCv1 value such as ``"A / B"`` (several
    legacy codes for one category) is not a single code, so ``plaid_pfc_v1`` is
    left out for it. When several categories map to one account (merged
    transfer directions, or a custom mapper), the first one's metadata is kept.
    """
    mapper = mapper or CategoryMapper()
    entries: dict[str, data.Open] = {}
    for row in rows:
        if not row.description or not row.detailed:
            continue
        if row.primary.startswith("TRANSFER_") and not include_transfers:
            continue
        account = mapper(row.primary, row.detailed)
        if account in entries:
            continue
        meta = data.new_metadata("<plaid-taxonomy>", 0)
        meta["plaid_pfc"] = row.detailed
        meta["plaid_pfc_description"] = row.description
        meta["plaid_pfc_icon"] = ICON_URL.format(primary=row.primary)
        if row.v1_detailed and row.v1_detailed != row.detailed and " / " not in row.v1_detailed:
            meta["plaid_pfc_v1"] = row.v1_detailed
        entries[account] = data.Open(meta, date, account, [], None)
    return [entries[account] for account in sorted(entries)]
