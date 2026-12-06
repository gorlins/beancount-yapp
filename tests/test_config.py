import sys

import pytest

from beancount_yapp.client import PlaidClient
from beancount_yapp.config import ClientOptions, ConfigError, PlaidSettings
from beancount_yapp.tokens import KeyringTokenStore


def test_from_env_defaults_to_production() -> None:
    s = PlaidSettings.from_env({"PLAID_CLIENT_ID": "id", "PLAID_SECRET": "sec"})
    assert s.environment == "production"
    assert s.host == "https://production.plaid.com"
    headers = s.client()._client_wrapper.get_headers()
    assert headers["PLAID-CLIENT-ID"] == "id"
    assert headers["PLAID-SECRET"] == "sec"


def test_from_env_sandbox_case_insensitive() -> None:
    s = PlaidSettings.from_env(
        {"PLAID_CLIENT_ID": "id", "PLAID_SECRET": "sec", "PLAID_ENV": "Sandbox"}
    )
    assert s.host == "https://sandbox.plaid.com"
    assert s.client()._client_wrapper.get_base_url() == s.host


def test_missing_settings() -> None:
    with pytest.raises(ConfigError, match="PLAID_SECRET"):
        PlaidSettings.from_env({"PLAID_CLIENT_ID": "id"})


def test_unknown_environment() -> None:
    with pytest.raises(ConfigError, match="development"):
        PlaidSettings("id", "sec", "development")


def test_secret_not_in_repr() -> None:
    assert "sec" not in repr(PlaidSettings("id", "sec"))


def test_from_env_loads_dotenv(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("PLAID_CLIENT_ID", raising=False)
    monkeypatch.delenv("PLAID_SECRET", raising=False)
    env = tmp_path / ".env"
    env.write_text("PLAID_CLIENT_ID=fromfile\nPLAID_SECRET=filesecret\n")
    s = PlaidSettings.from_env(dotenv_path=env)
    assert s.client_id == "fromfile"


def test_missing_dotenv_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "dotenv", None)  # makes `import dotenv` fail
    monkeypatch.setenv("PLAID_CLIENT_ID", "id")
    monkeypatch.setenv("PLAID_SECRET", "sec")
    assert PlaidSettings.from_env().client_id == "id"


def test_missing_dotenv_with_explicit_path_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "dotenv", None)
    with pytest.raises(ConfigError, match=r"beancount-yapp\[dotenv\]"):
        PlaidSettings.from_env(dotenv_path=".env")


def test_client_options_defaults() -> None:
    assert ClientOptions.from_env({}) == ClientOptions()
    assert ClientOptions().keyring_service == "plaid"


def test_client_options_from_env() -> None:
    options = ClientOptions.from_env(
        {
            "PLAID_KEYRING_SERVICE": "svc",
            "PLAID_CLIENT_NAME": "Me",
            "PLAID_COUNTRY_CODES": "US, CA,",
            "PLAID_LANGUAGE": "fr",
        }
    )
    assert options == ClientOptions("svc", "Me", ("US", "CA"), "fr")


def test_client_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLAID_KEYRING_SERVICE", "svc")
    monkeypatch.setenv("PLAID_COUNTRY_CODES", "CA")
    monkeypatch.delenv("PLAID_CLIENT_ID", raising=False)
    client = PlaidClient.from_env(client_name="Me")
    assert isinstance(client.tokens, KeyringTokenStore)
    assert client.tokens.service == "svc"
    assert client.country_codes == ("CA",)
    assert client.client_name == "Me"
