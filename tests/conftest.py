from unittest.mock import MagicMock

import pytest

from beancount_yapp.client import PlaidClient
from beancount_yapp.tokens import MemoryTokenStore


@pytest.fixture
def api() -> MagicMock:
    return MagicMock(name="PlaidApi")


@pytest.fixture
def tokens() -> MemoryTokenStore:
    return MemoryTokenStore({"bank": "access-sandbox-123"})


@pytest.fixture
def client(api: MagicMock, tokens: MemoryTokenStore) -> PlaidClient:
    return PlaidClient(api, tokens=tokens)
