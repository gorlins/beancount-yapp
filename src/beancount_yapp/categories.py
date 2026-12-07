"""Map Plaid personal finance categories to beancount accounts.

Plaid labels transactions with a *personal finance category* (PFC), a
``primary`` code such as ``FOOD_AND_DRINK`` and a ``detailed`` code such as
``FOOD_AND_DRINK_GROCERIES``. :class:`CategoryMapper` turns these into beancount
account names.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import ClassVar


def account_component(code: str) -> str:
    """Convert a PFC code to a beancount account component.

    >>> account_component("FOOD_AND_DRINK")
    'FoodAndDrink'
    """
    return code.replace("_", " ").title().replace(" ", "")


@dataclass
class CategoryMapper:
    """Map Plaid personal finance categories to beancount accounts.

    Args:
        hierarchy: Parent account -> PFC codes placed under it, e.g.
            ``{"Expenses:Home": ["RENT_AND_UTILITIES", "HOME_IMPROVEMENT"]}``.
            Codes may be primary (``FOOD_AND_DRINK``) or detailed
            (``FOOD_AND_DRINK_GROCERIES``); a detailed code wins over its primary.
        expense_parent: Parent for spending categories not in ``hierarchy``.
        income_parent: Parent for ``INCOME*`` categories not in ``hierarchy``.
        transfer_parent: Parent for ``TRANSFER_IN*`` / ``TRANSFER_OUT*`` and
            ``LOAN_DISBURSEMENTS`` categories not in ``hierarchy``.
        merge_transfer_directions: Map ``TRANSFER_IN_X`` and ``TRANSFER_OUT_X``
            to the same account, so transfer accounts work as clearing accounts
            that both legs of a transfer post to.

    Accounts are built as follows, for ``primary=P`` and ``detailed=P_D``:

    =====================  ==========================  ==============================
    category               rule                        example
    =====================  ==========================  ==============================
    spending               ``<parent>:P:D``            ``Expenses:FoodAndDrink:Groceries``
    ``INCOME``             ``<parent>:D``              ``Income:Wages``
    transfer (merged)      ``<parent>:D``              ``Assets:Transfers:Savings``
    transfer (unmerged)    ``<parent>:P:D``            ``Assets:Transfers:TransferIn:Savings``
    loan disbursement      ``<parent>:P:D``            ``Assets:Transfers:LoanDisbursements:Auto``
    =====================  ==========================  ==============================

    A loan disbursement is money borrowed, not spent, so by default it goes
    under ``transfer_parent`` as a clearing account, like a transfer.

    When merging, a trailing ``_IN`` / ``_OUT`` is also dropped from ``D``, so
    ``TRANSFER_IN_OTHER_TRANSFER_IN`` and ``TRANSFER_OUT_OTHER_TRANSFER_OUT``
    both map to ``Assets:Transfers:OtherTransfer``.
    """

    hierarchy: Mapping[str, Sequence[str]] = field(default_factory=dict)
    expense_parent: str = "Expenses"
    income_parent: str = "Income"
    transfer_parent: str = "Assets:Transfers"
    merge_transfer_directions: bool = True

    #: Primary categories that are clearing flows rather than spending, so they
    #: default to ``transfer_parent`` (keeping the ``<parent>:P:D`` rule).
    CLEARING_PRIMARIES: ClassVar[tuple[str, ...]] = ("LOAN_DISBURSEMENTS",)

    def __post_init__(self) -> None:
        # ``hierarchy`` is written parent -> codes for readability; invert it
        # for lookup by code.
        self._parent_by_code = {
            code: parent for parent, codes in self.hierarchy.items() for code in codes
        }

    def __call__(self, primary: str, detailed: str) -> str:
        detail = detailed.removeprefix(primary + "_")
        parent = self._parent_by_code.get(detailed) or self._parent_by_code.get(primary)

        if primary.startswith("INCOME"):
            return f"{parent or self.income_parent}:{account_component(detail)}"

        if primary.startswith("TRANSFER_"):
            parent = parent or self.transfer_parent
            if self.merge_transfer_directions:
                direction = primary.removeprefix("TRANSFER_")  # IN / OUT
                detail = detail.removesuffix("_" + direction)
                return f"{parent}:{account_component(detail)}"
            return f"{parent}:{account_component(primary)}:{account_component(detail)}"

        if parent is None and primary in self.CLEARING_PRIMARIES:
            parent = self.transfer_parent
        parent = parent or self.expense_parent
        return f"{parent}:{account_component(primary)}:{account_component(detail)}"
