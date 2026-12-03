from unittest.mock import MagicMock

import pytest

from beancount_yapp.plaid import MemoryTokenStore, PlaidClient


@pytest.fixture
def api() -> MagicMock:
    return MagicMock(name="PlaidApi")


@pytest.fixture
def tokens() -> MemoryTokenStore:
    return MemoryTokenStore({"bank": "access-sandbox-123"})


@pytest.fixture
def client(api: MagicMock, tokens: MemoryTokenStore) -> PlaidClient:
    return PlaidClient(api, tokens=tokens)
