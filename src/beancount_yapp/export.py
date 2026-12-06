"""Save Plaid API responses as (nearly) raw JSON files for the importers.

Each file is one API response page for one Plaid account, plus two top-level
keys: ``response_time`` (when the download ran) and ``account_id`` (the account
the request was scoped to). Files are named::

    <YYYY-MM-DDTHHMMSSZ>.<account label>.<kind>.<page>.json

e.g. ``2026-01-31T120000Z.checking-1234-BxBXxLj1.sync.0001.json``. The account
label is the slugified account name and mask plus the first
:data:`ACCOUNT_ID_CHARS` characters of the Plaid ``account_id``; ``kind`` is one
of :data:`KINDS`. All pages of one download share its timestamp.
"""

from __future__ import annotations

import datetime
import json
from collections.abc import Iterable, Mapping
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any

import pydantic
from slugify import slugify

#: ``/transactions/get``, ``/transactions/sync`` and ``/investments/transactions/get``.
KINDS = ("transactions", "sync", "investments")

#: How much of the Plaid ``account_id`` goes into file names.
ACCOUNT_ID_CHARS = 8


def to_plain(obj: Any) -> Any:
    """Convert a Plaid model, dataclass or mapping to JSON-compatible data.

    A Plaid model keeps only the fields it was given, under their API names, so
    a response converts back to the JSON Plaid sent.
    """
    if isinstance(obj, pydantic.BaseModel):
        obj = obj.model_dump(by_alias=True, exclude_unset=True)
    elif is_dataclass(obj) and not isinstance(obj, type):
        obj = {f.name: getattr(obj, f.name) for f in fields(obj)}
    if isinstance(obj, Mapping):
        return {str(k): to_plain(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [to_plain(v) for v in obj]
    if isinstance(obj, datetime.datetime) and obj.utcoffset() == datetime.timedelta(0):
        return obj.isoformat().replace("+00:00", "Z")  # Plaid's RFC 3339 form
    if isinstance(obj, datetime.date | datetime.datetime):
        return obj.isoformat()
    if isinstance(obj, str | int | float | bool) or obj is None:
        return obj
    return str(obj)


def account_label(account: Mapping[str, Any]) -> str:
    """File-name label for a Plaid account, e.g. ``checking-1234-BxBXxLj1``."""
    readable = slugify(f"{account.get('name') or ''} {account.get('mask') or ''}")
    short_id = str(account["account_id"])[:ACCOUNT_ID_CHARS]
    return f"{readable}-{short_id}" if readable else short_id


def file_name(when: datetime.datetime, account: Mapping[str, Any], kind: str, page: int) -> str:
    """Name of the file for one page of a download (``page`` counts from 1)."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}, not {kind!r}")
    stamp = when.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H%M%SZ")
    return f"{stamp}.{account_label(account)}.{kind}.{page:04d}.json"


def write_pages(
    pages: Iterable[Any],
    out_dir: str | Path,
    account: Mapping[str, Any],
    kind: str,
    *,
    response_time: datetime.datetime | None = None,
) -> list[Path]:
    """Write each response page to its own file and return the paths.

    ``account`` is the Plaid account (as from ``/accounts/get``) the requests
    were scoped to. Existing files are never overwritten.
    """
    when = response_time or datetime.datetime.now(datetime.UTC)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for page_number, page in enumerate(pages, start=1):
        doc = to_plain(page)
        doc["response_time"] = when.isoformat()
        doc["account_id"] = account["account_id"]
        path = out / file_name(when, account, kind, page_number)
        with path.open("x", encoding="utf-8") as f:
            json.dump(doc, f, indent=2, sort_keys=True)
            f.write("\n")
        paths.append(path)
    return paths


def latest_sync_cursor(out_dir: str | Path, account_id: str) -> str:
    """Return ``next_cursor`` from the newest sync file for ``account_id``, or ``""``.

    File names sort by download time, then page, so the last one holds the
    cursor to continue from.
    """
    short_id = account_id[:ACCOUNT_ID_CHARS]
    files = sorted(Path(out_dir).glob(f"*{short_id}.sync.*.json"))
    if not files:
        return ""
    cursor: str = json.loads(files[-1].read_text(encoding="utf-8"))["next_cursor"]
    return cursor
