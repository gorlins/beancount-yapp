# beancount-yapp

Yet Another Plaid Plugin for [beancount](https://github.com/beancount/beancount).

- **`beancount_yapp.client`** – `PlaidClient` to download account and transaction data from Plaid
  (with `config` for credentials, `tokens` for access-token storage, and the `yapp` CLI)
- **`beancount_yapp.fava`** – fava extensions to configure the plugin
- **`beancount_yapp.importers`** – [beangulp](https://github.com/beancount/beangulp) importers

## Installation

This package is not published to PyPI; install it directly from GitHub with [uv](https://docs.astral.sh/uv/):

```bash
uv add "beancount-yapp[fava,dotenv] @ git+https://github.com/gorlins/beancount-yapp"
```

Pin a release with `@v0.1.0` (or any tag/branch/commit) after the URL.

Optional extras:

| Extra    | Adds                                      |
|----------|-------------------------------------------|
| `fava`   | `fava` for the web extensions             |
| `dotenv` | `python-dotenv` to load a `.env` file     |

## Plaid usage

Set `PLAID_CLIENT_ID`, `PLAID_SECRET` and optionally `PLAID_ENV` (`production`
or `sandbox`) in the environment, or in a `.env` file (see `.env.example`;
needs the `dotenv` extra). Access
tokens are kept in the system keyring under a *profile* name per linked
institution.

```python
import datetime
from beancount_yapp.client import PlaidClient

client = PlaidClient()
accounts = client.get_accounts("my-bank")
result = client.sync_transactions("my-bank", cursor=saved_cursor)  # added/modified/removed
txns = client.get_transactions("my-bank", datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
```

The `yapp` command manages tokens and Items:

```bash
yapp set-token my-bank       # store an existing access token (prompted)
yapp profiles                # list profiles with a stored token
yapp link-token --product investments
yapp exchange my-broker <public_token>
yapp accounts my-bank
yapp remove my-bank          # irreversible; asks for confirmation
```

### Linking institutions in Fava

With the `fava` extra, the `beancount_yapp.fava` extension adds a **Plaid** page
to [Fava](https://beancount.github.io/fava/):

```beancount
2026-01-01 custom "fava-extension" "beancount_yapp.fava"
```

The page lists every linked profile with its institution, accounts (with the
account ids the importers need), balances and connection status. *Link a bank*
and *Link a brokerage* open Plaid Link for a new Item (`transactions` or
`investments`); afterwards you name the profile and Fava exchanges the public
token and stores the access token in the keyring, with no copying. Each profile
also has *Update* (Link's update mode, to reconnect when a login expires),
*Add or remove accounts*, and *Remove* (removes the Item from Plaid and deletes
its token). Plaid credentials come from the environment of the `fava` process
as above. Fava's `--read-only` mode disables everything but the listing.

Settings go in an optional dict, all keys optional:

```beancount
2026-01-01 custom "fava-extension" "beancount_yapp.fava" "{
  'profiles': ['my-bank'],     # also show these profiles
  'dotenv': '.env',            # credentials file, relative to the ledger
  'keyring_service': 'plaid',  # where access tokens are kept
  'client_name': 'beancount',  # name shown in Plaid Link
  'country_codes': ['US'],
  'language': 'en',
}"
```

The keyring can't list its entries, so yapp keeps an index of profile names
next to the tokens. Tokens stored with an older version aren't in it until they
are stored again; list them under `profiles` to show them anyway.

### Downloading and importing

`yapp download` saves raw Plaid responses, one file per account and per
response page:

```bash
yapp download my-bank -o downloads/               # /transactions/get, last 30 days
yapp download my-bank transactions --start 2026-01-01 --end 2026-06-30 -o downloads/
yapp download my-bank sync -o downloads/          # /transactions/sync, per-account cursor
yapp download my-broker investments -o downloads/ # /investments/transactions/get
yapp download my-bank sync --account <account_id> -o downloads/  # just one account
```

Files are named `<UTC time>.<account name>-<mask>-<id prefix>.<kind>.<page>.json`,
e.g. `2026-01-31T120000Z.checking-1234-BxBXxLj1.sync.0001.json`. Each holds the
response as returned by Plaid plus `response_time` and `account_id`. Sync
downloads continue from the `next_cursor` in that account's newest sync file.
Without `--account`, `investments` downloads investment accounts and the other
kinds download all remaining accounts.

Import them with beangulp, one importer per account (`yapp accounts my-bank`
lists the ids). The same importer reads both `/transactions/get` and
`/transactions/sync` files:

```python
# import.py
import beangulp
from beancount_yapp.categories import CategoryMapper
from beancount_yapp.importers import PlaidTransactionImporter

categorize = CategoryMapper()  # optional: add an Expenses:... posting

importers = [
    PlaidTransactionImporter(
        "Assets:Bank:Checking", "<checking account_id>", categorize=categorize
    ),
    PlaidTransactionImporter("Liabilities:Bank:Card", "<card account_id>", categorize=categorize),
]

if __name__ == "__main__":
    beangulp.Ingest(importers)()
```

```bash
python import.py extract downloads/ -e ledger.beancount
```

Transactions carry `plaid_id` metadata, so re-downloads and overlapping ranges
are marked as duplicates; repeated balance assertions (one per page) are too.
Pending transactions are skipped. Every other non-empty field Plaid returns is
kept as `plaid_`-prefixed metadata, with nested objects flattened
(`plaid_location_city`, `plaid_pf_detailed`, `plaid_payment_channel`, ...);
`plaid_payee` is a best guess at the payee from the merchant or counterparty.

Each file also yields a `balance` assertion from the account's current balance,
dated the day after Plaid's `last_updated_datetime` (or the download time) in
your local time zone (pass `tz=` to choose another), since beancount checks
balances at the start of a day. A balance taken mid-day may not include all of
that day's transactions yet; if an assertion fails for that reason, move its
date in your ledger. Its `plaid_as_of` metadata marks it as already imported, so
it is not added again at the original date. Pass `balance=False` to skip them.

Investment accounts use `PlaidInvestmentImporter`, which holds each security at
cost in its own account and cash in another:

```python
from beancount_yapp.importers import PlaidInvestmentImporter

PlaidInvestmentImporter(
    "Assets:Broker:IRA",  # parent account
    "<ira account_id>",
    # defaults shown; {account}, {symbol} and {subtype} are filled in
    security_account="{account}:{symbol}",  # Assets:Broker:IRA:VTI
    cash_account="{account}:Cash",
    income_account="Income:Investments:{subtype}",  # Income:Investments:Dividend
    fees_account="Expenses:Investments:Fees",
    gains_account="Income:Investments:Gains",
    transfer_account=None,  # e.g. "Assets:Transfers" for deposits
    commodities={"<security_id or ticker>": "COMMODITY"},  # if a ticker won't do
)
```

Buys are held at Plaid's price (or at their total cost if that doesn't add up),
sales reduce lots with `{}` and book a gain, dividends and interest go to the
income account, and each security's closing price becomes a `price` entry.
Transfers of securities and cancellations are flagged `!` for review, since
their cost basis is unknown. There is no balance assertion: Plaid's balance for
an investment account is its total value. Subclass and override
`other_account()` to route other cash, e.g. withheld tax, elsewhere.

`CategoryMapper` builds accounts from Plaid's personal finance categories
(`Expenses:FoodAndDrink:Groceries`, `Income:Wages`, `Assets:Transfers:Savings`).
Group categories under your own parents with `hierarchy`, e.g.
`CategoryMapper({"Expenses:Home": ["RENT_AND_UTILITIES", "HOME_IMPROVEMENT"]})`.
By default `TRANSFER_IN_X` and `TRANSFER_OUT_X` map to the same account so it
works as a clearing account for both legs of a transfer; pass
`merge_transfer_directions=False` to keep them apart.

Categories keep Plaid's grouping by default, so credit card payments
(`LOAN_PAYMENTS_CREDIT_CARD_PAYMENT`) are expenses. To treat them as transfers,
put them under a transfer parent:
`CategoryMapper({"Assets:Transfers": ["LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"]})`.

## Development

```bash
uv sync --all-extras
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy src
```

### Versioning

Versions are derived from git tags via [hatch-vcs](https://github.com/ofek/hatch-vcs).
To cut a release, tag a commit with a `v`-prefixed version and push the tag:

```bash
git tag v0.1.0 && git push origin v0.1.0
```

Untagged commits get a development version such as `0.1.1.dev3+g1a2b3c4`.
