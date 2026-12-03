import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from beancount_yapp.plaid import KeyringTokenStore, MemoryTokenStore, TokenNotFoundError
from beancount_yapp.plaid.tokens import require_token


class DictKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self.data:
            raise PasswordDeleteError(username)
        del self.data[(service, username)]


@pytest.fixture
def fake_keyring():  # type: ignore[no-untyped-def]
    old = keyring.get_keyring()
    backend = DictKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(old)


def test_keyring_store_roundtrip(fake_keyring: DictKeyring) -> None:
    store = KeyringTokenStore()
    assert store.get("bank") is None
    store.set("bank", "tok")
    assert fake_keyring.data[("plaid", "bank")] == "tok"
    assert store.get("bank") == "tok"
    store.delete("bank")
    assert store.get("bank") is None
    with pytest.raises(TokenNotFoundError):
        store.delete("bank")


def test_memory_store_and_require() -> None:
    store = MemoryTokenStore()
    with pytest.raises(TokenNotFoundError, match="bank"):
        require_token(store, "bank")
    store.set("bank", "tok")
    assert require_token(store, "bank") == "tok"
