import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from beancount_yapp.tokens import (
    PROFILE_INDEX,
    KeyringTokenStore,
    MemoryTokenStore,
    TokenNotFoundError,
    require_token,
)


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


def test_keyring_store_lists_profiles(fake_keyring: DictKeyring) -> None:
    store = KeyringTokenStore()
    assert store.profiles() == []
    store.set("broker", "t1")
    store.set("bank", "t2")
    store.set("bank", "t3")
    assert store.profiles() == ["bank", "broker"]
    store.delete("broker")
    assert store.profiles() == ["bank"]
    # A token stored before the index existed isn't listed, but still works.
    fake_keyring.data[("plaid", "old")] = "t4"
    assert store.profiles() == ["bank"]
    assert store.get("old") == "t4"


def test_keyring_store_drops_stale_index_entries(fake_keyring: DictKeyring) -> None:
    store = KeyringTokenStore()
    store.set("bank", "tok")
    del fake_keyring.data[("plaid", "bank")]
    with pytest.raises(TokenNotFoundError):
        store.delete("bank")
    assert store.profiles() == []


def test_keyring_store_index_name_is_reserved(fake_keyring: DictKeyring) -> None:
    store = KeyringTokenStore()
    store.set("bank", "tok")
    with pytest.raises(ValueError, match="reserved"):
        store.set(PROFILE_INDEX, "tok")
    assert store.get(PROFILE_INDEX) is None
    with pytest.raises(TokenNotFoundError):
        store.delete(PROFILE_INDEX)


def test_memory_store_profiles() -> None:
    assert MemoryTokenStore({"b": "1", "a": "2"}).profiles() == ["a", "b"]
