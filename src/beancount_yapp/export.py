"""Save Plaid API responses as (nearly) raw JSON files for the importers.

Each file is the JSON form of one API response for one Item (all its accounts),
plus a top-level ``response_time`` recording when it was fetched. Files are
named ``<YYYY-MM-DD>.<profile>.<kind>.json`` where ``kind`` is one of
:data:`KINDS`.
"""

from __future__ import annotations

import datetime
import json
import re
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any

#: ``/transactions/get``, ``/transactions/sync`` and ``/investments/transactions/get``.
KINDS = ("transactions", "sync", "investments")


def to_plain(obj: Any) -> Any:
    """Convert a Plaid model, dataclass or mapping to JSON-compatible data."""
    if hasattr(obj, "to_dict"):
        obj = obj.to_dict()
    elif is_dataclass(obj) and not isinstance(obj, type):
        obj = {f.name: getattr(obj, f.name) for f in fields(obj)}
    if isinstance(obj, Mapping):
        return {str(k): to_plain(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [to_plain(v) for v in obj]
    if isinstance(obj, datetime.date | datetime.datetime):
        return obj.isoformat()
    if isinstance(obj, str | int | float | bool) or obj is None:
        return obj
    return str(obj)


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower() or "item"


def write_response(
    response: Any,
    out_dir: str | Path,
    profile: str,
    kind: str,
    *,
    response_time: datetime.datetime | None = None,
) -> Path:
    """Write ``response`` to ``out_dir`` and return the file path."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}, not {kind!r}")
    when = response_time or datetime.datetime.now(datetime.UTC)
    doc = to_plain(response)
    doc["response_time"] = when.isoformat()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{when:%Y-%m-%d}.{slug(profile)}.{kind}.json"
    if path.exists():  # several downloads on one day: keep them all
        path = path.with_name(f"{when:%Y-%m-%dT%H%M%S}.{slug(profile)}.{kind}.json")
    path.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def latest_sync_cursor(out_dir: str | Path, profile: str) -> str:
    """Return ``next_cursor`` from the newest saved sync file for ``profile``, or ``""``."""
    files = sorted(Path(out_dir).glob(f"*.{slug(profile)}.sync.json"))
    for path in reversed(files):
        try:
            cursor = json.loads(path.read_text(encoding="utf-8")).get("next_cursor")
        except (OSError, ValueError, AttributeError):
            continue
        if cursor:
            return str(cursor)
    return ""
