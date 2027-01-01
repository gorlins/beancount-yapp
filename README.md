# beancount-yapp

Yet Another Plaid Plugin for [beancount](https://github.com/beancount/beancount).

- **`beancount_yapp.client`** – `PlaidClient` to download account and transaction data from Plaid
  (with `config` for credentials, `tokens` for access-token storage, and the `bean-yapp` CLI)
- **`beancount_yapp.fava`** – fava extensions to configure the plugin
- **`beancount_yapp.importers`** – [beangulp](https://github.com/beancount/beangulp) importers
- **`beancount_yapp.plugins`** – beancount plugins for the imported data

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

These optional variables apply to both the `bean-yapp` command and the Fava
extension:

| Variable                | Default          | Meaning                                         |
|-------------------------|------------------|-------------------------------------------------|
| `PLAID_KEYRING_SERVICE` | `plaid`          | keyring service holding the access tokens       |
| `PLAID_CLIENT_NAME`     | `beancount-yapp` | name Plaid Link shows                           |
| `PLAID_COUNTRY_CODES`   | `US`             | comma-separated countries of Link's institutions |
| `PLAID_LANGUAGE`        | `en`             | Plaid Link's language                           |

```python
import datetime
from beancount_yapp.client import PlaidClient

client = PlaidClient.from_env()  # options from the environment; or PlaidClient(...)
accounts = client.get_accounts("my-bank")
result = client.sync_transactions("my-bank", cursor=saved_cursor)  # added/modified/removed
txns = client.get_transactions("my-bank", datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
```

The `bean-yapp` command manages tokens and Items:

```bash
bean-yapp set-token my-bank       # store an existing access token (prompted)
bean-yapp profiles                # list profiles with a stored token
bean-yapp link-token --product investments
bean-yapp exchange my-broker <public_token>
bean-yapp accounts my-bank
bean-yapp remove my-bank          # irreversible; asks for confirmation
```

### Linking institutions in Fava

With the `fava` extra, the `beancount_yapp.fava` extension adds a **Plaid** page
to [Fava](https://beancount.github.io/fava/) that lists every linked profile
with its accounts and connection status, links new banks and brokerages through
Plaid Link with the access token stored straight in the keyring, and updates or
removes existing connections:

```beancount
2026-01-01 custom "fava-extension" "beancount_yapp.fava"
```

![Plaid page in Fava](docs/fava/images/plaid-link.png)

See [`docs/fava/plaid-link.md`](docs/fava/plaid-link.md) for how to use it and
its settings.

### Downloading and importing

`bean-yapp download` saves raw Plaid responses, one file per account and per
response page:

```bash
bean-yapp download my-bank -o downloads/               # /transactions/get, last 30 days
bean-yapp download my-bank transactions --start 2026-01-01 --end 2026-06-30 -o downloads/
bean-yapp download my-bank sync -o downloads/          # /transactions/sync, per-account cursor
bean-yapp download my-broker investments -o downloads/ # /investments/transactions/get
bean-yapp download my-bank sync --account <account_id> -o downloads/  # just one account
```

Files are named `<UTC time>.<account name>-<mask>-<id prefix>.<kind>.<page>.json`,
e.g. `2026-01-31T120000Z.checking-1234-BxBXxLj1.sync.0001.json`. Each holds the
response as returned by Plaid plus `response_time` and `account_id`. Sync
downloads continue from the `next_cursor` in that account's newest sync file.
Without `--account`, `investments` downloads investment accounts and the other
kinds download all remaining accounts.

Import them with beangulp, one importer per account (`bean-yapp accounts my-bank`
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
beangulp's fuzzy match (close date and amount) only pairs a transaction with
entries that have no `plaid_id`, such as ones imported from a CSV statement, so
two similar purchases a day or two apart are both kept.
Pending transactions are skipped. The non-empty fields Plaid returns about each
transaction are kept as `plaid_`-prefixed metadata, with nested objects
flattened (`plaid_location_city`, `plaid_pf_detailed`, `plaid_payment_channel`,
...), except Plaid's `datetime`, when the transaction posted, which is stored
as `datetime`. Fields that describe the account or Plaid rather than the transaction,
or that repeat other metadata, are left out: `plaid_account_owner`,
`plaid_running_balance`, `plaid_website`, and `plaid_pf_version`. So are the
fields about the transaction before it posted (`plaid_authorized_date`,
`plaid_authorized_datetime`, and `plaid_pending_transaction_id`), since pending
transactions are skipped and entries are dated when they post.
`plaid_transaction_type`, deprecated by Plaid, is kept only when
`plaid_payment_channel`, which replaces it, is missing. Pass `ignore_meta` to
leave out more; its keys may be glob patterns:

```python
PlaidTransactionImporter(
    "Assets:Bank:Checking",
    "<checking account_id>",
    ignore_meta=["plaid_location_*", "plaid_merchant_category_code"],
)
```

`plaid_id` is always kept, since deduplication relies on it. To bring back a
field left out by default, subclass and override `ignored_meta`.

Each file also yields a `balance` assertion from the account's current balance,
dated the day after Plaid's `last_updated_datetime` (or the download time) in
your local time zone (pass `tz=` to choose another), since beancount checks
balances at the start of a day. A balance taken mid-day may not include all of
that day's transactions yet; the plugin below corrects for those Plaid gives a
time for. If an assertion still fails for that reason, move its date in your ledger. Its `plaid_as_of` metadata marks it as already imported, so
it is not added again at the original date. Pass `balance=False` to skip them.

### Correcting mid-day balances

The `beancount_yapp.plugins.intraday_balances` plugin adds transactions that posted
after a balance was taken to the balance assertion:

```beancount
plugin "beancount_yapp.plugins.intraday_balances"
```

Say Plaid reports $10 at noon on January 10, and a later download brings a $5
deposit that posted at 14:00 that day:

```beancount
2026-01-10 * "Deposit"
  plaid_id: "..."
  datetime: "2026-01-10T14:00:00Z"
  Assets:Bank:Checking  5.00 USD
  Income:Other

2026-01-11 balance Assets:Bank:Checking  10.00 USD
  plaid_as_of: "2026-01-10T12:00:00+00:00"
  plaid_reported_balance: 10.00
```

When the ledger loads, the assertion checks $15 instead. The amount is computed
each time from `plaid_reported_balance`, which the importer records, so an amount
that was already adjusted isn't adjusted twice. To change such an assertion by
hand, edit or remove that metadata too. Assertions imported before it existed
use their amount.
Assertions without `plaid_as_of` are never changed.

This only works for transactions with a `datetime`, which Plaid returns for
[select institutions](https://plaid.com/docs/api/products/transactions/); don't
leave it out with `ignore_meta`. Transactions without one, or with a placeholder
time of midnight, are taken to be included in the balance. When Plaid gives no
`last_updated_datetime`, `plaid_as_of` is the download time, but the balance may
have been cached earlier, so a transaction that posted in between isn't corrected.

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

Loan disbursements (`LOAN_DISBURSEMENTS`) mirror loan payments: payments are
expenses (`Expenses:LoanPayments:CarPayment`) and disbursements are income
(`Income:LoanDisbursements:Auto`). When the loan account is imported too, its
leg and the cash leg cancel, so these work as clearing accounts that net to
zero; keep them out of income and spending totals. Put them in `hierarchy` to
place them elsewhere. Other categories keep Plaid's grouping by default, so credit card payments
(`LOAN_PAYMENTS_CREDIT_CARD_PAYMENT`) are expenses. To treat them as transfers,
put them under a transfer parent:
`CategoryMapper({"Assets:Transfers": ["LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"]})`.

### Opening the category accounts

Plaid publishes its personal finance category taxonomy as a CSV:
[pfc-taxonomy-all.csv](https://plaid.com/documents/pfc-taxonomy-all.csv).
`bean-yapp categories` downloads it and prints an `open` directive for every
account the default `CategoryMapper` maps a category to:

```bash
bean-yapp categories -o categories.beancount
bean-yapp categories pfc-taxonomy-all.csv -o categories.beancount  # from a saved copy
```

Each directive carries Plaid's code (`plaid_pfc`), description
(`plaid_pfc_description`), the primary category's icon (`plaid_pfc_icon`), and
the PFCv1 code when it differs (`plaid_pfc_v1`), for example:

```beancount
2000-01-01 open Expenses:FoodAndDrink:Groceries
  plaid_pfc: "FOOD_AND_DRINK_GROCERIES"
  plaid_pfc_description: "Purchases for fresh produce and groceries, including farmers' markets"
  plaid_pfc_icon: "https://plaid-category-icons.plaid.com/PFC_FOOD_AND_DRINK.png"
```

Transfer categories are left out, since transfer accounts are usually clearing
accounts you open yourself; pass `--include-transfers` to open them too, and
`--date` to change the date (default 2000-01-01). For your own hierarchy, call
`open_entries` from Python with your mapper:

```python
from beancount.parser import printer

from beancount_yapp.categories import CategoryMapper
from beancount_yapp.taxonomy import open_entries, read_taxonomy

mapper = CategoryMapper(
    {
        "Expenses:Needs": ["RENT_AND_UTILITIES", "MEDICAL", "FOOD_AND_DRINK_GROCERIES"],
        "Expenses:Wants": ["ENTERTAINMENT", "FOOD_AND_DRINK", "TRAVEL"],
    }
)
with open("categories.beancount", "w") as f:
    printer.print_entries(open_entries(read_taxonomy(), mapper), file=f)
```

Use the same mapper for the importers' `categorize=`, so imported postings land
in the accounts you opened.

## Development

```bash
uv sync --all-extras
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy src
make screenshots   # regenerate docs/fava/images (see docs/fava/screenshots.py)
```

### Versioning

Versions are derived from git tags via [hatch-vcs](https://github.com/ofek/hatch-vcs).
To cut a release, tag a commit with a `v`-prefixed version and push the tag:

```bash
git tag v0.1.0 && git push origin v0.1.0
```

Untagged commits get a development version such as `0.1.1.dev3+g1a2b3c4`.
