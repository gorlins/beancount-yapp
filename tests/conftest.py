from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from plaid import PlaidError
from plaid.errors import BadRequestError

from beancount_yapp.client import PlaidClient
from beancount_yapp.tokens import MemoryTokenStore


def api_error(code: str, message: str = "oops") -> BadRequestError:
    """The error plaid-python raises for a 400 response with this Plaid error."""
    return BadRequestError(
        body=PlaidError(error_type="ITEM_ERROR", error_code=code, error_message=message)
    )


def pager(response: Any) -> SimpleNamespace:
    """What a paginated plaid-python method returns: a pager holding the page's response."""
    return SimpleNamespace(response=response)


@pytest.fixture
def api() -> MagicMock:
    return MagicMock(name="Plaid")


@pytest.fixture
def tokens() -> MemoryTokenStore:
    return MemoryTokenStore({"bank": "access-sandbox-123"})


@pytest.fixture
def client(api: MagicMock, tokens: MemoryTokenStore) -> PlaidClient:
    return PlaidClient(api, tokens=tokens)
