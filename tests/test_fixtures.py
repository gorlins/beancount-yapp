"""Tests against static, synthetic Plaid JSON fixtures in ``tests/fixtures/plaid``.

The fixtures are invented data in the exact shape ``bean-yapp download`` writes:
raw Plaid responses (validated against plaid-python's response models) plus
``response_time`` and ``account_id``.

``expected.beancount`` is the beangulp-style extract output for the fixture
directory. After an intentional change, regenerate it with::

    UPDATE_GOLDEN=1 uv run pytest tests/test_fixtures.py
"""

import copy
import datetime
import io
import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from beancount import loader
from beancount.core import data
from beancount.parser import printer
from beangulp import extract
from plaid import (
    AccountsGetResponse,
    InvestmentsTransactionsGetResponse,
    TransactionsGetResponse,
    TransactionsSyncResponse,
)
from plaid.core.unchecked_base_model import construct_type

from beancount_yapp.categories import CategoryMapper
from beancount_yapp.cli import main
from beancount_yapp.client import PlaidClient
from beancount_yapp.export import latest_sync_cursor
from beancount_yapp.importers import (
    PlaidImporter,
    PlaidInvestmentImporter,
    PlaidTransactionImporter,
)

from .conftest import pager

FIXTURES = Path(__file__).parent / "fixtures" / "plaid"
GOLDEN = FIXTURES / "expected.beancount"
ADDED_KEYS = ("response_time", "account_id")

CHECKING_ID = "BxBXxLj1m4HMXBm9WZZmCWVbPjX16EHwv99vp"
CARD_ID = "Pp1Vpkl9w8sajvK6oEEKtr7vZxBnGpf7LxxLE"
IRA_ID = "k67E4xKvMlhmleEa4pg9hlwGGNnnEeixPolGm"

MODELS = {
    "transactions": TransactionsGetResponse,
    "sync": TransactionsSyncResponse,
    "investments": InvestmentsTransactionsGetResponse,
}


def fixture_files() -> list[Path]:
    return sorted(FIXTURES.glob("*.json"))


def kind_of(path: Path) -> str:
    return path.name.split(".")[-3]


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())  # type: ignore[no-any-return]


def raw_response(path: Path) -> dict[str, Any]:
    """The fixture without the keys ``bean-yapp download`` adds: what Plaid sent."""
    return {k: v for k, v in load(path).items() if k not in ADDED_KEYS}


def as_model(path: Path) -> Any:
    """The fixture as plaid-python reads the response: unvalidated, as it does."""
    return construct_type(type_=MODELS[kind_of(path)], object_=copy.deepcopy(raw_response(path)))


def importers() -> list[PlaidImporter]:
    categorize = CategoryMapper()
    imps: list[PlaidImporter] = [
        PlaidTransactionImporter(account, account_id, categorize=categorize, tz=datetime.UTC)
        for account, account_id in [
            ("Assets:Bank:Checking", CHECKING_ID),
            ("Liabilities:Bank:Card", CARD_ID),
        ]
    ]
    imps.append(
        PlaidInvestmentImporter(
            "Assets:Broker:IRA", IRA_ID, transfer_account="Assets:Transfers:Contributions"
        )
    )
    return imps


@pytest.mark.parametrize("path", fixture_files(), ids=lambda p: p.name)
def test_fixture_matches_plaid_schema(path: Path) -> None:
    doc = load(path)
    assert set(ADDED_KEYS) <= doc.keys()
    # Raises if the shape doesn't match plaid-python's model.
    MODELS[kind_of(path)].model_validate(raw_response(path))


def run_extract(paths: list[str]) -> tuple[list[Any], data.Entries]:
    """Mimic ``beangulp extract``: identify, extract, sort, deduplicate."""
    imps = importers()
    extracted = []
    for path in paths:
        matches = [imp for imp in imps if imp.identify(path)]
        assert len(matches) <= 1, f"{path} claimed by several importers"
        if matches:
            (imp,) = matches
            extracted.append(
                (path, extract.extract_from_file(imp, path, []), imp.account(path), imp)
            )
    extract.sort_extracted_entries(extracted)
    existing: data.Entries = []
    for _, entries, _, imp in extracted:
        imp.deduplicate(entries, existing)
        existing.extend(entries)
    return extracted, existing


def test_import_matches_golden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(FIXTURES)  # keep file names in the output relative
    extracted, _ = run_extract([p.name for p in fixture_files()])
    assert {Path(p).name.split(".")[-3] for p, *_ in extracted} == set(MODELS)

    out = io.StringIO()
    extract.print_extracted_entries(extracted, out)
    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.write_text(out.getvalue())
    assert out.getvalue() == GOLDEN.read_text()


def test_imported_entries_load_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    """The non-duplicate entries form a valid ledger, balance assertions included."""
    monkeypatch.chdir(FIXTURES)
    _, entries = run_extract([p.name for p in fixture_files()])
    kept = [e for e in entries if extract.DUPLICATE not in e.meta]
    accounts = sorted(
        {p.account for e in kept if isinstance(e, data.Transaction) for p in e.postings}
    )
    accounts = sorted(set(accounts) | {e.account for e in kept if isinstance(e, data.Balance)})
    out = io.StringIO()
    out.write("".join(f"2026-01-01 open {a}\n" for a in [*accounts, "Equity:Opening"]))
    out.write("2026-01-01 pad Assets:Bank:Checking Equity:Opening\n")
    out.write("2026-01-01 pad Liabilities:Bank:Card Equity:Opening\n")
    printer.print_entries(kept, file=out)
    _, errors, _ = loader.load_string(out.getvalue())
    assert not errors, errors


def _accounts(*paths: Path) -> Any:
    return construct_type(
        type_=AccountsGetResponse, object_={"accounts": [load(p)["accounts"][0] for p in paths]}
    )


def test_sync_download_round_trip(client: PlaidClient, api: MagicMock, tmp_path: Path) -> None:
    """Plaid model responses -> bean-yapp download -> files equal to the fixtures."""
    pages = sorted(FIXTURES.glob("*.sync.*.json"))
    api.accounts.get.return_value = _accounts(pages[0])
    api.transactions.sync.side_effect = [as_model(p) for p in pages]

    assert main(["download", "bank", "sync", "-o", str(tmp_path)], client=client) == 0

    written = sorted(tmp_path.glob("*.json"))
    assert [p.name.split(".", 1)[1] for p in written] == [p.name.split(".", 1)[1] for p in pages]
    for got, want in zip(written, pages, strict=True):
        got_doc, want_doc = load(got), load(want)
        del got_doc["response_time"], want_doc["response_time"]
        assert got_doc == want_doc
    assert latest_sync_cursor(tmp_path, CARD_ID) == load(pages[-1])["next_cursor"]
    assert [c.kwargs["cursor"] for c in api.transactions.sync.call_args_list] == [
        "",
        load(pages[0])["next_cursor"],
    ]


def test_get_download_round_trip(client: PlaidClient, api: MagicMock, tmp_path: Path) -> None:
    (page,) = FIXTURES.glob("*.transactions.*.json")
    api.accounts.get.return_value = _accounts(page)
    api.transactions.get.return_value = pager(as_model(page))

    argv = ["download", "bank", "-o", str(tmp_path), "--start", "2026-01-01", "--end", "2026-01-31"]
    assert main(argv, client=client) == 0

    (got,) = tmp_path.glob("*.json")
    assert got.name.split(".", 1)[1] == page.name.split(".", 1)[1]
    got_doc, want_doc = load(got), load(page)
    del got_doc["response_time"], want_doc["response_time"]
    assert got_doc == want_doc
