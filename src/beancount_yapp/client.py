"""A thin, testable wrapper around the Plaid API.

Each method takes a *profile* name, looks up that Item's access token in a
:class:`~beancount_yapp.tokens.TokenStore`, and calls Plaid. Paginated
endpoints are fetched in full.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from plaid import Plaid, PlaidError
from plaid.core.api_error import ApiError

from .config import ClientOptions, PlaidSettings
from .tokens import KeyringTokenStore, TokenStore, require_token

#: Maximum history Plaid will backfill for transactions.
MAX_DAYS_REQUESTED = 730
#: Page size for ``/transactions/get`` and ``/investments/transactions/get`` (Plaid max).
PAGE_SIZE = 500
PFC_VERSION = "v2"

_SYNC_MUTATION_ERROR = "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION"


def plaid_error_code(exc: ApiError) -> str | None:
    """Plaid's ``error_code`` from an API error, if it carries one."""
    return exc.body.error_code if isinstance(exc.body, PlaidError) else None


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
        api: A ready :class:`plaid.Plaid` client. If omitted, one is built from ``settings``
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
        api: Plaid | None = None,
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

    @classmethod
    def from_env(cls, **kwargs: Any) -> PlaidClient:
        """A client configured from the environment (and ``.env``, see :mod:`.config`).

        Options come from :meth:`ClientOptions.from_env`; credentials are read
        from the environment on first use, so commands that only touch stored
        tokens work without them. Keyword arguments are passed to the constructor.
        """
        options = ClientOptions.from_env()
        kwargs.setdefault("tokens", KeyringTokenStore(options.keyring_service))
        kwargs.setdefault("client_name", options.client_name)
        kwargs.setdefault("country_codes", options.country_codes)
        kwargs.setdefault("language", options.language)
        return cls(**kwargs)

    @property
    def api(self) -> Plaid:
        if self._api is None:
            self._api = (self._settings or PlaidSettings.from_env()).client()
        return self._api

    def _token(self, profile: str) -> str:
        return require_token(self.tokens, profile)

    # --- Accounts ---------------------------------------------------------

    def get_accounts(self, profile: str) -> Any:
        """Return the ``/accounts/get`` response (accounts with balances)."""
        return self.api.accounts.get(access_token=self._token(profile))

    # --- Items --------------------------------------------------------------

    def get_item(self, profile: str) -> Any:
        """Return the ``/item/get`` response: the Item's institution, products and error."""
        return self.api.item.get(access_token=self._token(profile))

    def get_institution(self, institution_id: str) -> Any:
        """Return the ``/institutions/get_by_id`` response, with optional metadata and status."""
        return self.api.institutions.get_by_id(
            institution_id=institution_id,
            country_codes=list(self.country_codes),
            options={
                "include_optional_metadata": True,
                "include_status": True,
                "include_auth_metadata": True,
            },
        )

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
        options: dict[str, Any] = {
            "include_personal_finance_category": True,
            "personal_finance_category_version": PFC_VERSION,
            "days_requested": self.days_requested,
        }
        if account_id:
            options["account_id"] = account_id

        has_more = True
        while has_more:
            response = self.api.transactions.sync(
                access_token=access_token, cursor=cursor, options=options
            )
            yield response
            has_more = bool(response.has_more)
            cursor = response.next_cursor

    def sync_pages(
        self,
        profile: str,
        cursor: str = "",
        account_id: str | None = None,
        *,
        max_restarts: int = 3,
    ) -> list[Any]:
        """Return every raw ``/transactions/sync`` page since ``cursor``.

        Pages are only returned once the run completes. If Plaid reports that
        data changed mid-pagination, the run restarts from the original
        ``cursor`` (as Plaid recommends), up to ``max_restarts`` times. Passing
        ``account_id`` gives an account-scoped cursor.
        """
        for attempt in range(max_restarts + 1):
            try:
                return list(self.iter_sync_pages(profile, cursor, account_id))
            except ApiError as e:
                if plaid_error_code(e) == _SYNC_MUTATION_ERROR and attempt < max_restarts:
                    continue
                raise
        raise AssertionError("unreachable")  # pragma: no cover

    def sync_transactions(
        self,
        profile: str,
        cursor: str = "",
        account_id: str | None = None,
        *,
        max_restarts: int = 3,
    ) -> SyncResult:
        """Fetch all transaction changes since ``cursor``, merged into one result.

        See :meth:`sync_pages` for restart behavior.
        """
        result = SyncResult(next_cursor=cursor)
        for page in self.sync_pages(profile, cursor, account_id, max_restarts=max_restarts):
            result.added.extend(page.added)
            result.modified.extend(page.modified)
            result.removed.extend(page.removed)
            result.accounts = list(page.accounts)
            result.next_cursor = page.next_cursor
        return result

    def iter_transaction_pages(
        self,
        profile: str,
        start_date: datetime.date,
        end_date: datetime.date,
        account_ids: Sequence[str] | None = None,
    ) -> Iterator[Any]:
        """Yield raw ``/transactions/get`` pages for a date range."""
        access_token = self._token(profile)

        def request(offset: int) -> Any:
            options: dict[str, Any] = {
                "count": PAGE_SIZE,
                "offset": offset,
                "include_personal_finance_category": True,
                "personal_finance_category_version": PFC_VERSION,
                "days_requested": self.days_requested,
            }
            if account_ids:
                options["account_ids"] = list(account_ids)
            # A pager; this reads only the page it requested.
            return self.api.transactions.get(
                access_token=access_token,
                start_date=start_date,
                end_date=end_date,
                options=options,
            ).response

        return _iter_pages(request, "transactions", "total_transactions")

    def iter_investment_transaction_pages(
        self,
        profile: str,
        start_date: datetime.date,
        end_date: datetime.date,
        account_ids: Sequence[str] | None = None,
    ) -> Iterator[Any]:
        """Yield raw ``/investments/transactions/get`` pages for a date range."""
        access_token = self._token(profile)

        def request(offset: int) -> Any:
            options: dict[str, Any] = {"count": PAGE_SIZE, "offset": offset}
            if account_ids:
                options["account_ids"] = list(account_ids)
            return self.api.investments.get_transactions(
                access_token=access_token,
                start_date=start_date,
                end_date=end_date,
                options=options,
            ).response

        return _iter_pages(request, "investment_transactions", "total_investment_transactions")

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
        pages = self.iter_transaction_pages(profile, start_date, end_date, account_ids)
        return _merge_pages(pages, "transactions")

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
        pages = self.iter_investment_transaction_pages(profile, start_date, end_date, account_ids)
        return _merge_pages(pages, "investment_transactions")

    # --- Link / Item management -------------------------------------------

    def create_link_token(
        self,
        products: Sequence[str] = ("transactions",),
        *,
        update_profile: str | None = None,
        account_selection: bool = False,
    ) -> str:
        """Create a Plaid Link token.

        Args:
            products: Plaid products to request for a new Item, e.g.
                ``("transactions",)`` or ``("investments",)``.
            update_profile: If given, create a token for Link *update mode* to
                repair or re-consent the existing Item for this profile;
                ``products`` is then ignored.
            account_selection: In update mode, also let the user add or
                remove accounts shared with the Item.
        """
        kwargs: dict[str, Any] = {
            "client_name": self.client_name,
            "country_codes": list(self.country_codes),
            "language": self.language,
            "user": {"client_user_id": self.client_user_id},
        }
        if update_profile:
            kwargs["access_token"] = self._token(update_profile)
            if account_selection:
                kwargs["update"] = {"account_selection_enabled": True}
        else:
            kwargs["products"] = list(products)
            if "transactions" in products:
                kwargs["transactions"] = {"days_requested": self.days_requested}
        return str(self.api.link.create_token(**kwargs).link_token)

    def exchange_public_token(self, profile: str, public_token: str) -> str:
        """Exchange a Link ``public_token`` and store the access token under ``profile``.

        Returns the new access token.
        """
        response = self.api.item.exchange_public_token(public_token=public_token)
        access_token = str(response.access_token)
        self.tokens.set(profile, access_token)
        return access_token

    def remove_item(self, profile: str, *, forget_token: bool = True) -> Any:
        """Remove the profile's Item from Plaid (stops billing; irreversible).

        The stored access token is deleted afterwards unless ``forget_token`` is false.
        """
        response = self.api.item.remove(access_token=self._token(profile))
        if forget_token:
            self.tokens.delete(profile)
        return response


def _iter_pages(request: Callable[[int], Any], items_field: str, total_field: str) -> Iterator[Any]:
    """Yield pages of an offset-paginated endpoint until ``total_field`` items are read."""
    seen = 0
    while True:
        response = request(seen)
        count = len(getattr(response, items_field))
        seen += count
        yield response
        if not count or seen >= getattr(response, total_field):
            return


def _merge_pages(pages: Iterator[Any], items_field: str) -> Any:
    """The last page, copied with ``items_field`` holding every page's items."""
    items: list[Any] = []
    response: Any = None
    for response in pages:
        items.extend(getattr(response, items_field))
    return response.model_copy(update={items_field: items})
