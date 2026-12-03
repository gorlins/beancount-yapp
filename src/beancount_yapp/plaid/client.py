"""A thin, testable wrapper around the Plaid API.

Each method takes a *profile* name, looks up that Item's access token in a
:class:`~beancount_yapp.plaid.tokens.TokenStore`, and calls Plaid. Paginated
endpoints are fetched in full.
"""

from __future__ import annotations

import datetime
import json
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import plaid
from plaid.api import plaid_api
from plaid.model.accounts_get_request import AccountsGetRequest
from plaid.model.country_code import CountryCode
from plaid.model.investments_transactions_get_request import InvestmentsTransactionsGetRequest
from plaid.model.investments_transactions_get_request_options import (
    InvestmentsTransactionsGetRequestOptions,
)
from plaid.model.item_public_token_exchange_request import ItemPublicTokenExchangeRequest
from plaid.model.item_remove_request import ItemRemoveRequest
from plaid.model.link_token_create_request import LinkTokenCreateRequest
from plaid.model.link_token_create_request_user import LinkTokenCreateRequestUser
from plaid.model.link_token_transactions import LinkTokenTransactions
from plaid.model.personal_finance_category_version import PersonalFinanceCategoryVersion
from plaid.model.products import Products
from plaid.model.transactions_get_request import TransactionsGetRequest
from plaid.model.transactions_get_request_options import TransactionsGetRequestOptions
from plaid.model.transactions_sync_request import TransactionsSyncRequest
from plaid.model.transactions_sync_request_options import TransactionsSyncRequestOptions

from beancount_yapp.plaid.config import PlaidSettings
from beancount_yapp.plaid.tokens import KeyringTokenStore, TokenStore, require_token

#: Maximum history Plaid will backfill for transactions.
MAX_DAYS_REQUESTED = 730
#: Page size for ``/transactions/get`` and ``/investments/transactions/get`` (Plaid max).
PAGE_SIZE = 500
PFC_VERSION = "v2"

_SYNC_MUTATION_ERROR = "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION"


def plaid_error_code(exc: plaid.ApiException) -> str | None:
    """Extract Plaid's ``error_code`` from an API exception, if present."""
    try:
        body = json.loads(exc.body or "")
    except (TypeError, ValueError):
        return None
    code = body.get("error_code") if isinstance(body, dict) else None
    return code if isinstance(code, str) else None


@dataclass
class SyncResult:
    """Accumulated result of a full ``/transactions/sync`` run."""

    added: list[Any] = field(default_factory=list)
    modified: list[Any] = field(default_factory=list)
    removed: list[Any] = field(default_factory=list)
    accounts: list[Any] = field(default_factory=list)
    #: Cursor to pass to the next sync to receive only newer changes.
    next_cursor: str = ""


class PlaidClient:
    """Plaid API client bound to a token store.

    Args:
        api: A ready ``PlaidApi``. If omitted, one is built from ``settings``
            (or from the environment, see :meth:`PlaidSettings.from_env`) on
            first use.
        settings: Plaid credentials, used only when ``api`` is omitted.
        tokens: Where access tokens are stored; defaults to the system keyring.
        client_name: Name shown to the user in Plaid Link.
        client_user_id: Stable id for the end user, required by Plaid Link.
        days_requested: Transaction history to request when linking/syncing.
    """

    def __init__(
        self,
        api: plaid_api.PlaidApi | None = None,
        *,
        settings: PlaidSettings | None = None,
        tokens: TokenStore | None = None,
        client_name: str = "beancount-yapp",
        client_user_id: str = "beancount-yapp-user",
        country_codes: Sequence[str] = ("US",),
        language: str = "en",
        days_requested: int = MAX_DAYS_REQUESTED,
    ) -> None:
        self._api = api
        self._settings = settings
        self.tokens: TokenStore = tokens if tokens is not None else KeyringTokenStore()
        self.client_name = client_name
        self.client_user_id = client_user_id
        self.country_codes = tuple(country_codes)
        self.language = language
        self.days_requested = days_requested

    @property
    def api(self) -> plaid_api.PlaidApi:
        if self._api is None:
            settings = self._settings or PlaidSettings.from_env()
            self._api = plaid_api.PlaidApi(plaid.ApiClient(settings.to_configuration()))
        return self._api

    def _token(self, profile: str) -> str:
        return require_token(self.tokens, profile)

    # --- Accounts ---------------------------------------------------------

    def get_accounts(self, profile: str) -> Any:
        """Return the ``/accounts/get`` response (accounts with balances)."""
        return self.api.accounts_get(AccountsGetRequest(access_token=self._token(profile)))

    # --- Transactions -----------------------------------------------------

    def iter_sync_pages(
        self, profile: str, cursor: str = "", account_id: str | None = None
    ) -> Iterator[Any]:
        """Yield raw ``/transactions/sync`` pages starting from ``cursor``.

        An empty cursor starts from the beginning of the Item's history. Prefer
        :meth:`sync_transactions`, which also recovers from mutations during
        pagination.
        """
        access_token = self._token(profile)
        opts: dict[str, Any] = {
            "include_personal_finance_category": True,
            "personal_finance_category_version": PersonalFinanceCategoryVersion(PFC_VERSION),
            "days_requested": self.days_requested,
        }
        if account_id:
            opts["account_id"] = account_id
        options = TransactionsSyncRequestOptions(**opts)

        has_more = True
        while has_more:
            response = self.api.transactions_sync(
                TransactionsSyncRequest(access_token=access_token, cursor=cursor, options=options)
            )
            yield response
            has_more = bool(response["has_more"])
            cursor = response["next_cursor"]

    def sync_transactions(
        self,
        profile: str,
        cursor: str = "",
        account_id: str | None = None,
        *,
        max_restarts: int = 3,
    ) -> SyncResult:
        """Fetch all transaction changes since ``cursor``.

        If Plaid reports that data changed mid-pagination, the whole run is
        restarted from the original ``cursor`` (as Plaid recommends), up to
        ``max_restarts`` times.
        """
        for attempt in range(max_restarts + 1):
            result = SyncResult(next_cursor=cursor)
            try:
                for page in self.iter_sync_pages(profile, cursor, account_id):
                    result.added.extend(page["added"])
                    result.modified.extend(page["modified"])
                    result.removed.extend(page["removed"])
                    result.accounts = list(page["accounts"])
                    result.next_cursor = page["next_cursor"]
            except plaid.ApiException as e:
                if plaid_error_code(e) == _SYNC_MUTATION_ERROR and attempt < max_restarts:
                    continue
                raise
            return result
        raise AssertionError("unreachable")  # pragma: no cover

    def get_transactions(
        self,
        profile: str,
        start_date: datetime.date,
        end_date: datetime.date,
        account_ids: Sequence[str] | None = None,
    ) -> Any:
        """Return ``/transactions/get`` for a date range with *all* transactions.

        The returned response is the last page, with its ``transactions`` list
        replaced by every page's transactions, so ``accounts`` and ``item`` are
        available alongside.
        """
        access_token = self._token(profile)

        def request(offset: int) -> Any:
            opts: dict[str, Any] = {
                "count": PAGE_SIZE,
                "offset": offset,
                "include_personal_finance_category": True,
                "personal_finance_category_version": PersonalFinanceCategoryVersion(PFC_VERSION),
                "days_requested": self.days_requested,
            }
            if account_ids:
                opts["account_ids"] = list(account_ids)
            return self.api.transactions_get(
                TransactionsGetRequest(
                    access_token=access_token,
                    start_date=start_date,
                    end_date=end_date,
                    options=TransactionsGetRequestOptions(**opts),
                )
            )

        return _fetch_all(request, "transactions", "total_transactions")

    def get_investment_transactions(
        self,
        profile: str,
        start_date: datetime.date,
        end_date: datetime.date,
        account_ids: Sequence[str] | None = None,
    ) -> Any:
        """Return ``/investments/transactions/get`` with *all* transactions.

        As with :meth:`get_transactions`, the last page is returned with its
        ``investment_transactions`` holding every page's results; ``securities``
        and ``accounts`` are included.
        """
        access_token = self._token(profile)

        def request(offset: int) -> Any:
            opts: dict[str, Any] = {"count": PAGE_SIZE, "offset": offset}
            if account_ids:
                opts["account_ids"] = list(account_ids)
            return self.api.investments_transactions_get(
                InvestmentsTransactionsGetRequest(
                    access_token=access_token,
                    start_date=start_date,
                    end_date=end_date,
                    options=InvestmentsTransactionsGetRequestOptions(**opts),
                )
            )

        return _fetch_all(request, "investment_transactions", "total_investment_transactions")

    # --- Link / Item management -------------------------------------------

    def create_link_token(
        self,
        products: Sequence[str] = ("transactions",),
        *,
        update_profile: str | None = None,
    ) -> str:
        """Create a Plaid Link token.

        Args:
            products: Plaid products to request for a new Item, e.g.
                ``("transactions",)`` or ``("investments",)``.
            update_profile: If given, create a token for Link *update mode* to
                repair or re-consent the existing Item for this profile;
                ``products`` is then ignored.
        """
        kwargs: dict[str, Any] = {
            "client_name": self.client_name,
            "country_codes": [CountryCode(c) for c in self.country_codes],
            "language": self.language,
            "user": LinkTokenCreateRequestUser(client_user_id=self.client_user_id),
        }
        if update_profile:
            kwargs["access_token"] = self._token(update_profile)
        else:
            kwargs["products"] = [Products(p) for p in products]
            if "transactions" in products:
                kwargs["transactions"] = LinkTokenTransactions(days_requested=self.days_requested)
        response = self.api.link_token_create(LinkTokenCreateRequest(**kwargs))
        return str(response["link_token"])

    def exchange_public_token(self, profile: str, public_token: str) -> str:
        """Exchange a Link ``public_token`` and store the access token under ``profile``.

        Returns the new access token.
        """
        response = self.api.item_public_token_exchange(
            ItemPublicTokenExchangeRequest(public_token=public_token)
        )
        access_token = str(response["access_token"])
        self.tokens.set(profile, access_token)
        return access_token

    def remove_item(self, profile: str, *, forget_token: bool = True) -> Any:
        """Remove the profile's Item from Plaid (stops billing; irreversible).

        The stored access token is deleted afterwards unless ``forget_token`` is false.
        """
        response = self.api.item_remove(ItemRemoveRequest(access_token=self._token(profile)))
        if forget_token:
            self.tokens.delete(profile)
        return response


def _fetch_all(request: Callable[[int], Any], items_field: str, total_field: str) -> Any:
    """Page through an offset-paginated endpoint until ``total_field`` items are read."""
    items: list[Any] = []
    while True:
        response = request(len(items))
        page = list(response[items_field])
        items.extend(page)
        if not page or len(items) >= response[total_field]:
            break
    response[items_field] = items
    return response
