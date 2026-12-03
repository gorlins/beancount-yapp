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
yapp link-token --product investments
yapp exchange my-broker <public_token>
yapp accounts my-bank
yapp remove my-bank          # irreversible; asks for confirmation
```

### Downloading and importing

`yapp download` saves the raw Plaid response for one Item as
`<date>.<profile>.<kind>.json`:

```bash
yapp download my-bank -o downloads/               # /transactions/get, last 30 days
yapp download my-bank transactions --start 2026-01-01 --end 2026-06-30 -o downloads/
yapp download my-bank sync -o downloads/          # /transactions/sync from the last saved cursor
yapp download my-broker investments -o downloads/ # /investments/transactions/get
```

Import them with beangulp, mapping Plaid account ids to beancount accounts
(`yapp accounts my-bank` lists the ids):

```python
# import.py
import beangulp
from beancount_yapp.categories import CategoryMapper
from beancount_yapp.importers import TransactionsImporter

importers = [
    TransactionsImporter(
        {
            "<checking account_id>": "Assets:Bank:Checking",
            "<card account_id>": "Liabilities:Bank:Card",
        },
        categorize=CategoryMapper(),  # optional: add an Expenses:... posting
    ),
]

if __name__ == "__main__":
    beangulp.Ingest(importers)()
```

```bash
python import.py extract downloads/ -e ledger.beancount
```

Transactions carry `plaid_id` metadata, so re-downloads and overlapping ranges
are marked as duplicates. Pending transactions are skipped. Investment files are
downloaded but not imported yet.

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
