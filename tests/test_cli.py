from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from beancount_yapp.cli import main
from beancount_yapp.client import PlaidClient
from beancount_yapp.tokens import MemoryTokenStore


def test_set_token_prompts(
    client: PlaidClient, tokens: MemoryTokenStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("beancount_yapp.cli.getpass", lambda prompt: "secret-tok")
    assert main(["set-token", "card"], client=client) == 0
    assert tokens.get("card") == "secret-tok"


def test_remove_requires_confirmation(
    client: PlaidClient, api: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    assert main(["remove", "bank"], client=client) == 1
    api.item.remove.assert_not_called()

    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    assert main(["remove", "bank"], client=client) == 0
    api.item.remove.assert_called_once()


def test_link_token_default_product(
    client: PlaidClient, api: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    api.link.create_token.return_value = SimpleNamespace(link_token="link-1")
    assert main(["link-token"], client=client) == 0
    assert capsys.readouterr().out.strip() == "link-1"
    assert api.link.create_token.call_args.kwargs["products"] == ["transactions"]


def test_missing_profile_is_error(client: PlaidClient, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["accounts", "nope"], client=client) == 1
    assert "nope" in capsys.readouterr().err


def test_profiles(
    client: PlaidClient, tokens: MemoryTokenStore, capsys: pytest.CaptureFixture[str]
) -> None:
    tokens.set("broker", "tok")
    assert main(["profiles"], client=client) == 0
    assert capsys.readouterr().out == "bank\nbroker\n"
