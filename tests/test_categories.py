import pytest

from beancount_yapp.categories import NEEDS_WANTS, CategoryMapper, account_component, plaid_payee


def test_account_component() -> None:
    assert account_component("FOOD_AND_DRINK") == "FoodAndDrink"


@pytest.mark.parametrize(
    ("primary", "detailed", "expected"),
    [
        ("FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES", "Expenses:FoodAndDrink:Groceries"),
        ("INCOME", "INCOME_WAGES", "Income:Wages"),
        ("TRANSFER_OUT", "TRANSFER_OUT_SAVINGS", "Assets:Transfers"),
    ],
)
def test_default_mapper(primary: str, detailed: str, expected: str) -> None:
    assert CategoryMapper()(primary, detailed) == expected


@pytest.mark.parametrize(
    ("primary", "detailed", "expected"),
    [
        # detailed override beats primary mapping
        ("FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES", "Expenses:Needs:FoodAndDrink:Groceries"),
        ("FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE", "Expenses:Wants:FoodAndDrink:Coffee"),
        ("LOAN_PAYMENTS", "LOAN_PAYMENTS_CAR_PAYMENT", "Liabilities:Z:LoanPayments:CarPayment"),
        ("TRANSFER_IN", "TRANSFER_IN_DEPOSIT", "Assets:Z:Transfers"),
        ("TRAVEL", "TRAVEL_FLIGHTS", "Expenses:Wants:Travel:Flights"),
        ("OTHER", "OTHER_OTHER", "Expenses:Other:Other"),
    ],
)
def test_needs_wants(primary: str, detailed: str, expected: str) -> None:
    assert CategoryMapper(NEEDS_WANTS)(primary, detailed) == expected


def test_plaid_payee() -> None:
    assert plaid_payee({"merchant_name": "Corner Cafe"}) == "Corner Cafe"
    assert (
        plaid_payee({"merchant_name": None, "counterparties": [{"name": "A"}, {"name": "B"}]})
        == "B"
    )
    assert plaid_payee({}) is None
