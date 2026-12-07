import pytest

from beancount_yapp.categories import CategoryMapper, account_component


def test_account_component() -> None:
    assert account_component("FOOD_AND_DRINK") == "FoodAndDrink"


@pytest.mark.parametrize(
    ("primary", "detailed", "expected"),
    [
        ("FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES", "Expenses:FoodAndDrink:Groceries"),
        ("INCOME", "INCOME_WAGES", "Income:Wages"),
        ("TRANSFER_IN", "TRANSFER_IN_SAVINGS", "Assets:Transfers:Savings"),
        ("TRANSFER_OUT", "TRANSFER_OUT_SAVINGS", "Assets:Transfers:Savings"),
        ("TRANSFER_IN", "TRANSFER_IN_OTHER_TRANSFER_IN", "Assets:Transfers:OtherTransfer"),
        ("TRANSFER_OUT", "TRANSFER_OUT_OTHER_TRANSFER_OUT", "Assets:Transfers:OtherTransfer"),
        (
            "LOAN_DISBURSEMENTS",
            "LOAN_DISBURSEMENTS_AUTO",
            "Assets:Transfers:LoanDisbursements:Auto",
        ),
        ("LOAN_PAYMENTS", "LOAN_PAYMENTS_CAR_PAYMENT", "Expenses:LoanPayments:CarPayment"),
    ],
)
def test_defaults(primary: str, detailed: str, expected: str) -> None:
    assert CategoryMapper()(primary, detailed) == expected


def test_custom_parents_and_unmerged_transfers() -> None:
    mapper = CategoryMapper(
        expense_parent="Expenses:Spending",
        income_parent="Income:Plaid",
        transfer_parent="Assets:Clearing",
        merge_transfer_directions=False,
    )
    assert mapper("TRAVEL", "TRAVEL_FLIGHTS") == "Expenses:Spending:Travel:Flights"
    assert mapper("INCOME", "INCOME_DIVIDENDS") == "Income:Plaid:Dividends"
    assert mapper("TRANSFER_IN", "TRANSFER_IN_SAVINGS") == "Assets:Clearing:TransferIn:Savings"
    assert mapper("TRANSFER_OUT", "TRANSFER_OUT_SAVINGS") == "Assets:Clearing:TransferOut:Savings"


HIERARCHY = {
    "Expenses:Needs": ["FOOD_AND_DRINK_GROCERIES"],
    "Expenses:Wants": ["FOOD_AND_DRINK", "TRAVEL"],
    "Liabilities:Loans": ["LOAN_PAYMENTS"],
    "Assets:Z:Transfers": ["TRANSFER_IN", "TRANSFER_OUT"],
}


@pytest.mark.parametrize(
    ("primary", "detailed", "expected"),
    [
        # detailed code beats its primary
        ("FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES", "Expenses:Needs:FoodAndDrink:Groceries"),
        ("FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE", "Expenses:Wants:FoodAndDrink:Coffee"),
        ("LOAN_PAYMENTS", "LOAN_PAYMENTS_CAR_PAYMENT", "Liabilities:Loans:LoanPayments:CarPayment"),
        ("TRANSFER_IN", "TRANSFER_IN_DEPOSIT", "Assets:Z:Transfers:Deposit"),
        ("OTHER", "OTHER_OTHER", "Expenses:Other:Other"),
    ],
)
def test_hierarchy(primary: str, detailed: str, expected: str) -> None:
    assert CategoryMapper(HIERARCHY)(primary, detailed) == expected


def test_loan_disbursements_follow_transfer_parent_and_hierarchy() -> None:
    assert (
        CategoryMapper(transfer_parent="Assets:Clearing")(
            "LOAN_DISBURSEMENTS", "LOAN_DISBURSEMENTS_PERSONAL"
        )
        == "Assets:Clearing:LoanDisbursements:Personal"
    )
    mapper = CategoryMapper({"Liabilities:Loans": ["LOAN_DISBURSEMENTS"]})
    assert (
        mapper("LOAN_DISBURSEMENTS", "LOAN_DISBURSEMENTS_STUDENT")
        == "Liabilities:Loans:LoanDisbursements:Student"
    )
