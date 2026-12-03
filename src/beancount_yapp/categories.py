"""Helpers for Plaid transaction fields: payees and personal finance categories.

Plaid labels transactions with a *personal finance category* (PFC), a
``primary`` code such as ``FOOD_AND_DRINK`` and a ``detailed`` code such as
``FOOD_AND_DRINK_GROCERIES``. :class:`CategoryMapper` turns these into beancount
account names.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any


def account_component(code: str) -> str:
    """Convert a PFC code to a beancount account component.

    >>> account_component("FOOD_AND_DRINK")
    'FoodAndDrink'
    """
    return code.replace("_", " ").title().replace(" ", "")


def plaid_payee(transaction: Mapping[str, Any]) -> str | None:
    """Best-guess payee: the merchant name, else the last counterparty's name."""
    merchant = transaction.get("merchant_name")
    if merchant:
        return str(merchant)
    counterparties = transaction.get("counterparties") or []
    if counterparties:
        name = counterparties[-1].get("name")
        return str(name) if name else None
    return None


#: Example hierarchy splitting expenses into needs and wants. Pass it as
#: ``CategoryMapper(NEEDS_WANTS)`` or use it as a template for your own.
NEEDS_WANTS: dict[str, list[str]] = {
    "Expenses:Needs": [
        "MEDICAL",
        "BANK_FEES",
        "RENT_AND_UTILITIES",
        "HOME_IMPROVEMENT",
        "PERSONAL_CARE",
        "GENERAL_SERVICES",
        "GOVERNMENT_AND_NON_PROFIT",
        "TRANSPORTATION",
        "FOOD_AND_DRINK_GROCERIES",
        "GENERAL_MERCHANDISE_SUPERSTORES",
        "GENERAL_MERCHANDISE_DISCOUNT_STORES",
        "GENERAL_MERCHANDISE_DEPARTMENT_STORES",
        "GENERAL_MERCHANDISE_OFFICE_SUPPLIES",
        "GENERAL_MERCHANDISE_PET_SUPPLIES",
    ],
    "Assets:Z:Transfers": ["TRANSFER_IN", "TRANSFER_OUT"],
    "Liabilities:Z": ["LOAN_PAYMENTS"],
    "Expenses:Wants": [
        "ENTERTAINMENT",
        "GENERAL_MERCHANDISE",
        "GOVERNMENT_AND_NON_PROFIT_DONATIONS",
        "FOOD_AND_DRINK",
        "TRAVEL",
    ],
}


@dataclass
class CategoryMapper:
    """Map Plaid personal finance categories to beancount accounts.

    Args:
        hierarchy: Parent account -> PFC codes placed under it. Codes may be
            primary (``FOOD_AND_DRINK``) or detailed
            (``FOOD_AND_DRINK_GROCERIES``); a detailed code wins over its primary.
        default_parent: Parent for categories not in ``hierarchy``.
        transfer_account: Account for ``TRANSFER_*`` categories not in
            ``hierarchy``. Transfers ignore the detailed code.

    Mapping rules, for ``primary=P`` and ``detailed=P_D``:

    * ``INCOME*``: ``Income:D`` (e.g. ``Income:Wages``).
    * ``TRANSFER*``: the mapped parent, or ``transfer_account``.
    * otherwise: ``<parent>:P:D``, e.g. ``Expenses:FoodAndDrink:Groceries``.
    """

    hierarchy: Mapping[str, Sequence[str]] = field(default_factory=dict)
    default_parent: str = "Expenses"
    transfer_account: str = "Assets:Transfers"

    def __post_init__(self) -> None:
        self._parents = {code: parent for parent, codes in self.hierarchy.items() for code in codes}

    def __call__(self, primary: str, detailed: str) -> str:
        detail = detailed.removeprefix(primary + "_")
        if primary.startswith("TRANSFER"):
            return self._parents.get(primary, self.transfer_account)
        if primary.startswith("INCOME"):
            return f"{account_component(primary)}:{account_component(detail)}"
        parent = self._parents.get(detailed) or self._parents.get(primary) or self.default_parent
        return f"{parent}:{account_component(primary)}:{account_component(detail)}"
