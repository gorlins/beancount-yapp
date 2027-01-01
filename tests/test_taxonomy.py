import datetime
import io
import urllib.request
from pathlib import Path

import pytest

from beancount_yapp.categories import CategoryMapper
from beancount_yapp.cli import main
from beancount_yapp.taxonomy import TAXONOMY_URL, TaxonomyRow, open_entries, read_taxonomy

# A made-up excerpt in the shape of Plaid's pfc-taxonomy-all.csv, note row included.
CSV = """\
PFCv2 Primary,PFCv2 Detailed,PFCv2 Description,PFCv1 Primary,PFCv1 Detailed,PFCv1 Description
"Note: a made-up note row, as Plaid's file has",,,,,
INCOME,INCOME_WAGES,Paychecks,INCOME,INCOME_WAGES,Paychecks
FOOD_AND_DRINK,FOOD_AND_DRINK_GROCERIES,"Groceries, shops",FOOD_AND_DRINK,FOOD_AND_DRINK_GROCERIES,
FOOD_AND_DRINK,FOOD_AND_DRINK_COFFEE,Coffee shops,FOOD_AND_DRINK,FOOD_AND_DRINK_COFFEE,Coffee
TRAVEL,TRAVEL_TRAINS,Trains,TRAVEL,TRAVEL_PUBLIC_TRANSIT,Transit
TRANSFER_IN,TRANSFER_IN_SAVINGS,From savings,TRANSFER_IN,TRANSFER_IN_SAVINGS,From savings
TRANSFER_OUT,TRANSFER_OUT_SAVINGS,To savings,TRANSFER_OUT,TRANSFER_OUT_SAVINGS,To savings
"""


@pytest.fixture
def rows() -> list[TaxonomyRow]:
    return read_taxonomy(io.StringIO(CSV))


def test_read_taxonomy_stream_and_path(rows: list[TaxonomyRow], tmp_path: Path) -> None:
    assert rows[2] == TaxonomyRow(
        "FOOD_AND_DRINK",
        "FOOD_AND_DRINK_GROCERIES",
        "Groceries, shops",
        "FOOD_AND_DRINK_GROCERIES",
    )
    path = tmp_path / "taxonomy.csv"
    path.write_text(CSV, encoding="utf-8")
    assert read_taxonomy(path) == read_taxonomy(str(path)) == rows


def test_open_entries_defaults(rows: list[TaxonomyRow]) -> None:
    entries = open_entries(rows)
    assert [e.account for e in entries] == [
        "Expenses:FoodAndDrink:Coffee",
        "Expenses:FoodAndDrink:Groceries",
        "Expenses:Travel:Trains",
        "Income:Wages",
    ]
    assert {e.date for e in entries} == {datetime.date(2000, 1, 1)}
    groceries = entries[1].meta
    assert groceries["plaid_pfc"] == "FOOD_AND_DRINK_GROCERIES"
    assert groceries["plaid_pfc_description"] == "Groceries, shops"
    assert groceries["plaid_pfc_icon"] == (
        "https://plaid-category-icons.plaid.com/PFC_FOOD_AND_DRINK.png"
    )
    assert "plaid_pfc_v1" not in groceries  # same code in v1
    assert entries[2].meta["plaid_pfc_v1"] == "TRAVEL_PUBLIC_TRANSIT"


def test_open_entries_skips_combined_v1_codes() -> None:
    # Made-up rows: one with a combined PFCv1 value, one with a single v1 code.
    combined = TaxonomyRow(
        "OTHER",
        "OTHER_OTHER",
        "Made-up combined row",
        "LEGACY_A / LEGACY_B",
    )
    single = TaxonomyRow("OTHER", "OTHER_SINGLE", "Made-up single row", "LEGACY_C")
    entries = open_entries(
        [combined, single],
        lambda primary, detailed: f"Expenses:{detailed.title().replace('_', ':')}",
    )
    by_account = {e.account: e.meta for e in entries}
    assert "plaid_pfc_v1" not in by_account["Expenses:Other:Other"]
    assert by_account["Expenses:Other:Other"]["plaid_pfc"] == "OTHER_OTHER"
    assert by_account["Expenses:Other:Single"]["plaid_pfc_v1"] == "LEGACY_C"


def test_open_entries_transfers_merge_into_one_account(rows: list[TaxonomyRow]) -> None:
    entries = open_entries(rows, include_transfers=True, date=datetime.date(2024, 1, 1))
    transfers = [e for e in entries if e.account.startswith("Assets:Transfers")]
    assert [e.account for e in transfers] == ["Assets:Transfers:Savings"]
    assert transfers[0].meta["plaid_pfc"] == "TRANSFER_IN_SAVINGS"  # first one wins
    assert transfers[0].date == datetime.date(2024, 1, 1)


def test_open_entries_custom_hierarchy(rows: list[TaxonomyRow]) -> None:
    mapper = CategoryMapper(
        {"Expenses:Needs": ["FOOD_AND_DRINK_GROCERIES"], "Expenses:Wants": ["FOOD_AND_DRINK"]}
    )
    accounts = [e.account for e in open_entries(rows, mapper)]
    assert "Expenses:Needs:FoodAndDrink:Groceries" in accounts
    assert "Expenses:Wants:FoodAndDrink:Coffee" in accounts


def test_cli_categories(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "taxonomy.csv"
    path.write_text(CSV, encoding="utf-8")
    # No Plaid client or credentials needed.
    assert main(["categories", str(path), "--date", "2024-01-01"]) == 0
    out = capsys.readouterr().out
    assert "2024-01-01 open Income:Wages\n" in out
    assert 'plaid_pfc_description: "Coffee shops"' in out
    assert "Transfers" not in out

    target = tmp_path / "accounts.beancount"
    assert main(["categories", str(path), "-o", str(target), "--include-transfers"]) == 0
    assert "2000-01-01 open Assets:Transfers:Savings" in target.read_text(encoding="utf-8")


class _Response(io.BytesIO):
    """A stand-in for urlopen's response: bytes, as a context manager."""


def test_read_taxonomy_downloads_by_default(
    rows: list[TaxonomyRow], monkeypatch: pytest.MonkeyPatch
) -> None:
    requested = []

    def urlopen(url: str, timeout: float) -> _Response:
        requested.append(url)
        return _Response(("﻿" + CSV).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert read_taxonomy() == rows
    assert requested == [TAXONOMY_URL]


def test_cli_categories_downloads_by_default(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda url, timeout: _Response(CSV.encode("utf-8"))
    )
    assert main(["categories"]) == 0
    assert "open Expenses:FoodAndDrink:Groceries" in capsys.readouterr().out
