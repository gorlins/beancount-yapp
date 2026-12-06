"""Fava extensions for configuring beancount-yapp.

Requires the ``fava`` extra: ``beancount-yapp[fava]``. Enable them in a ledger
with ``custom "fava-extension" "beancount_yapp.fava"``; see
:mod:`beancount_yapp.fava.link` for the settings.
"""

from .link import PlaidLink

__all__ = ["PlaidLink"]
