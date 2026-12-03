import sys

import plaid
import pytest

from beancount_yapp.config import ConfigError, PlaidSettings


def test_from_env_defaults_to_production() -> None:
    s = PlaidSettings.from_env({"PLAID_CLIENT_ID": "id", "PLAID_SECRET": "sec"})
    assert s.environment == "production"
    assert s.host == plaid.Environment.Production
    conf = s.to_configuration()
    assert conf.api_key == {"clientId": "id", "secret": "sec"}


def test_from_env_sandbox_case_insensitive() -> None:
    s = PlaidSettings.from_env(
        {"PLAID_CLIENT_ID": "id", "PLAID_SECRET": "sec", "PLAID_ENV": "Sandbox"}
    )
    assert s.host == plaid.Environment.Sandbox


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
