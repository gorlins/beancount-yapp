"""Fava extension to link institutions with Plaid and see what is linked.

Enable it in the ledger::

    2026-01-01 custom "fava-extension" "beancount_yapp.fava"

An optional second argument is a Python dict of settings::

    2026-01-01 custom "fava-extension" "beancount_yapp.fava" "{'profiles': ['my-bank']}"

``profiles`` lists profiles to show even if the keyring's profile index doesn't
have them. Everything else comes from the environment of the Fava process, as
for the ``yapp`` command (see :mod:`beancount_yapp.config`).

The page lists every profile in the keyring (and in ``profiles``) with its
institution, accounts and connection status, and opens Plaid Link to add a new
institution or to update an existing connection. A new Item's public token is
exchanged on the server and the access token goes straight to the keyring.
"""

from __future__ import annotations

import re
import typing
from collections.abc import Callable, Iterable
from dataclasses import dataclass, fields
from functools import cached_property, wraps
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

from fava.ext import ExtensionConfigError, FavaExtensionBase, extension_endpoint
from flask import Response, jsonify, request
from plaid import PlaidError, Products
from plaid.core.api_error import ApiError as PlaidApiError

from ..client import PlaidClient
from ..config import ConfigError, PlaidSettings
from ..export import to_plain
from ..tokens import PROFILE_INDEX, TokenNotFoundError

if TYPE_CHECKING:  # pragma: no cover
    from fava.core import FavaLedger

#: Profile names: kept to characters that are easy to type on the command line.
PROFILE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
#: Plaid error codes that the user can fix with Link's update mode.
UPDATE_ERROR_CODES = frozenset(
    {"ITEM_LOGIN_REQUIRED", "PENDING_EXPIRATION", "PENDING_DISCONNECT", "INVALID_UPDATED_USERNAME"}
)

#: Products Link can request for a new Item.
PRODUCTS = frozenset(typing.get_args(typing.get_args(Products)[0]))

JSON = dict[str, Any]


class ApiError(Exception):
    """An error to report to the page with an HTTP status."""

    def __init__(self, status: HTTPStatus, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.extra = extra


def plaid_error(exc: PlaidApiError) -> JSON:
    """Plaid's error object (``error_code``, ``error_message``, ...) from an API error."""
    if isinstance(exc.body, PlaidError):
        return {
            "error_type": exc.body.error_type,
            "error_code": exc.body.error_code,
            "error_message": exc.body.error_message,
            "display_message": exc.body.display_message,
        }
    return {"error_code": None, "error_message": str(exc.body or exc)}


def _problem(status: HTTPStatus, detail: str, **extra: Any) -> Response:
    """An RFC 9457 problem object, the shape Fava's own API uses for errors."""
    res = jsonify({"title": status.phrase, "status": status.value, "detail": detail, **extra})
    res.status_code = status.value
    res.content_type = "application/problem+json"
    return res


def _endpoint(
    name: str, methods: list[str] | None = None
) -> Callable[[Callable[[PlaidLink], JSON]], Callable[[PlaidLink], Response]]:
    """Make a method an extension endpoint answering JSON.

    The errors an endpoint expects become JSON problem replies.
    """

    def decorator(func: Callable[[PlaidLink], JSON]) -> Callable[[PlaidLink], Response]:
        @wraps(func)
        def wrapper(self: PlaidLink) -> Response:
            try:
                return jsonify(func(self))
            except ApiError as e:
                return _problem(e.status, e.detail, **e.extra)
            except TokenNotFoundError as e:
                return _problem(HTTPStatus.NOT_FOUND, str(e))
            except ConfigError as e:
                return _problem(HTTPStatus.SERVICE_UNAVAILABLE, str(e))
            except PlaidApiError as e:
                err = plaid_error(e)
                detail = err.get("display_message") or err.get("error_message") or str(e)
                return _problem(HTTPStatus.BAD_GATEWAY, f"Plaid: {detail}", plaid_error=err)

        # fava's decorator is typed for functions that already return a Response.
        mark: Any = extension_endpoint(name, methods)
        return mark(wrapper)  # type: ignore[no-any-return]

    return decorator


@dataclass(frozen=True)
class LinkSettings:
    """Settings from the extension's config dict; see the module docstring."""

    profiles: tuple[str, ...] = ()

    @classmethod
    def from_config(cls, config: object) -> LinkSettings:
        if config is None:
            return cls()
        if not isinstance(config, dict):
            raise ValueError("the config must be a dict")
        unknown = sorted(set(config) - {f.name for f in fields(cls)})
        if unknown:
            raise ValueError(f"unknown settings {unknown}; expected 'profiles'")
        profiles = config.get("profiles", ())
        if isinstance(profiles, str) or not isinstance(profiles, Iterable):
            raise ValueError("'profiles' must be a list of strings")
        names = tuple(profiles)
        if not all(isinstance(p, str) for p in names):
            raise ValueError("'profiles' must be a list of strings")
        return cls(profiles=names)


def check_profile(name: object) -> str:
    """Return ``name`` if it is a valid new profile name, else raise :class:`ApiError`."""
    if not isinstance(name, str) or not PROFILE_PATTERN.fullmatch(name) or name == PROFILE_INDEX:
        raise ApiError(
            HTTPStatus.BAD_REQUEST,
            "Profile names are 1-64 letters, digits, '.', '_' or '-', starting with a letter "
            "or digit.",
        )
    return name


def item_summary(client: PlaidClient, profile: str) -> JSON:
    """What the page shows about a profile: its Item, institution, accounts, and any error.

    The Item, its status, the institution, and the accounts are passed on as
    Plaid sent them, with every field it set, for the page's details view.
    Plaid errors are reported in ``error`` rather than raised, so that a broken
    connection is shown (with ``needs_update`` when Link's update mode can fix
    it) instead of failing the whole page. The institution is extra: if it
    can't be fetched, it is left out without an error.
    """
    out: JSON = {
        "profile": profile,
        "linked": False,
        "item": None,
        "status": None,
        "institution": None,
        "accounts": [],
        "error": None,
        "needs_update": False,
    }
    if not client.tokens.get(profile):
        out["error"] = {"error_code": None, "error_message": "No access token in the keyring."}
        return out
    try:
        response = to_plain(client.get_item(profile))
    except PlaidApiError as e:
        out["error"] = plaid_error(e)
    else:
        out["linked"] = True
        out["item"] = response.get("item")
        out["status"] = response.get("status")
        out["error"] = (out["item"] or {}).get("error")
        institution_id = (out["item"] or {}).get("institution_id")
        if institution_id:
            try:
                institution = client.get_institution(institution_id)
            except PlaidApiError:
                pass
            else:
                out["institution"] = to_plain(institution).get("institution")
        try:
            accounts = to_plain(client.get_accounts(profile))["accounts"]
        except PlaidApiError as e:
            out["error"] = out["error"] or plaid_error(e)
        else:
            out["accounts"] = accounts
    code = (out["error"] or {}).get("error_code")
    out["needs_update"] = code in UPDATE_ERROR_CODES
    return out


class PlaidLink(FavaExtensionBase):
    """Link institutions with Plaid and show which profiles are connected."""

    report_title = "Plaid"
    has_js_module = True

    def __init__(self, ledger: FavaLedger, config: str | None = None) -> None:
        super().__init__(ledger, config)
        try:
            self.settings = LinkSettings.from_config(self.config)
        except (TypeError, ValueError) as e:
            raise ExtensionConfigError(SyntaxError(str(e)), config or "") from e

    @cached_property
    def client(self) -> PlaidClient:
        """The Plaid client, configured from the environment on first use."""
        return PlaidClient.from_env()

    def _body(self) -> JSON:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Expected a JSON object.")
        return body

    def _known_profile(self, name: object) -> str:
        if not isinstance(name, str) or not self.client.tokens.get(name):
            raise ApiError(HTTPStatus.NOT_FOUND, f"No access token stored for profile {name!r}.")
        return name

    # --- Endpoints --------------------------------------------------------

    @_endpoint("profiles")
    def profiles(self) -> JSON:
        """The profiles to show, and the Plaid environment (or why it's not configured)."""
        try:
            environment: str | None = PlaidSettings.from_env().environment
            config_error = None
        except ConfigError as e:
            environment, config_error = None, str(e)
        stored = set(self.client.tokens.profiles()) if config_error is None else set()
        names = sorted(stored | set(self.settings.profiles))
        return {"profiles": names, "environment": environment, "config_error": config_error}

    @_endpoint("item")
    def item(self) -> JSON:
        """Details of one profile's Item: ``?profile=<name>``."""
        profile = request.args.get("profile", "")
        if not profile:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Missing 'profile'.")
        return item_summary(self.client, profile)

    @_endpoint("link_token", methods=["POST"])
    def link_token(self) -> JSON:
        """Create a Link token.

        Body: ``{"products": [...]}`` for a new Item, or ``{"update_profile":
        name, "account_selection": bool}`` for update mode.
        """
        body = self._body()
        update = body.get("update_profile")
        if update:
            token = self.client.create_link_token(
                update_profile=self._known_profile(update),
                account_selection=bool(body.get("account_selection")),
            )
        else:
            products = body.get("products") or ["transactions"]
            if not isinstance(products, list) or not all(isinstance(p, str) for p in products):
                raise ApiError(HTTPStatus.BAD_REQUEST, "'products' must be a list of strings.")
            unknown = sorted(set(products) - PRODUCTS)
            if unknown:
                raise ApiError(HTTPStatus.BAD_REQUEST, f"Unknown Plaid products: {unknown}")
            token = self.client.create_link_token(products)
        return {"link_token": token}

    @_endpoint("exchange", methods=["POST"])
    def exchange(self) -> JSON:
        """Exchange a new Item's public token; store its access token under a profile.

        Body: ``{"profile": name, "public_token": token}``. An existing profile
        is never overwritten, since its Item would be left linked (and billed)
        without a token to remove it.
        """
        body = self._body()
        profile = check_profile(body.get("profile"))
        public_token = body.get("public_token")
        if not isinstance(public_token, str) or not public_token:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Missing 'public_token'.")
        if self.client.tokens.get(profile):
            raise ApiError(
                HTTPStatus.CONFLICT,
                f"Profile {profile!r} already has an access token; choose another name.",
            )
        self.client.exchange_public_token(profile, public_token)
        return item_summary(self.client, profile)

    @_endpoint("remove", methods=["POST"])
    def remove(self) -> JSON:
        """Remove a profile's Item from Plaid and delete its token. Body: ``{"profile": name}``."""
        profile = self._known_profile(self._body().get("profile"))
        self.client.remove_item(profile)
        return {"removed": profile}
