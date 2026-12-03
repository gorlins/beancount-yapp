"""Map Plaid personal finance categories to beancount accounts.

Plaid labels transactions with a *personal finance category* (PFC), a
``primary`` code such as ``FOOD_AND_DRINK`` and a ``detailed`` code such as
``FOOD_AND_DRINK_GROCERIES``. :class:`CategoryMapper` turns these into beancount
account names.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field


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
