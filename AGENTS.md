# AGENTS.md

Guidance for AI coding agents (and humans) working in this repository.

## Project overview

`beancount-yapp` ("Yet Another Plaid Plugin") is a Python package for
[beancount](https://github.com/beancount/beancount) v3. Its parts:

| Module / subpackage                               | Purpose                                      | Extra    |
|---------------------------------------------------|----------------------------------------------|----------|
| `beancount_yapp.{client,config,tokens,cli}`       | Download account/transaction data from Plaid | (core)   |
| `beancount_yapp.fava`                             | Fava extensions for configuring the plugin   | `[fava]` |
| `beancount_yapp.importers`                        | beangulp importers for the downloaded data   | (core)   |

It is **not published to PyPI**; users install it directly from GitHub with
`uv add "beancount-yapp[fava,dotenv] @ git+https://github.com/gorlins/beancount-yapp"`.

## Layout

```
src/beancount_yapp/   package source (src layout)
  config.py           PlaidSettings: credentials from env / .env
  tokens.py           TokenStore protocol; keyring and in-memory stores
  client.py           PlaidClient: accounts, transactions (sync/get), Link, Items
  cli.py              `yapp` console script
  export.py           save raw Plaid responses as JSON (`yapp download`)
  categories.py       CategoryMapper: personal finance category -> account
  fava/               fava extensions: link.py (PlaidLink: endpoints), PlaidLink.js
                      (page script), templates/PlaidLink.html
  importers/          beangulp importers: base.py (PlaidImporter base class),
                      transactions.py (PlaidTransactionImporter: get + sync),
                      investments.py (PlaidInvestmentImporter)
tests/                pytest tests (unit tests; no network)
  integration/        tests against the real Plaid sandbox (marker plaid_sandbox)
pyproject.toml        metadata, deps, tool config (hatchling + hatch-vcs)
uv.lock               committed lockfile
```

## Development commands

Use `uv` for everything; do not use bare `pip`.

```bash
uv sync --all-extras              # install package + all extras + dev group
uv run pytest                     # unit tests (sandbox tests deselected)
uv run pytest -m plaid_sandbox    # Plaid sandbox tests; need PLAID_CLIENT_ID/SECRET
uv run ruff check .               # lint
uv run ruff format .              # format
uv run mypy src                   # type check (strict)
```

All four checks must pass before committing; CI (`.github/workflows/ci.yml`)
runs them on Python 3.11–3.14. `.github/workflows/integration.yml` runs the
sandbox tests with the secrets of the `plaid-sandbox` GitHub environment.

## Conventions

- Python >= 3.11. Full type hints; mypy runs in strict mode.
- Imports within the package:
  - Same package or below: always relative (`from .client import ...`,
    `from .importers.base import ...`).
  - Going up a level (`from ..x import ...`) should be rare and is a judgment
    call; an absolute `beancount_yapp...` import is often clearer there. Needing
    many upward imports suggests the code belongs elsewhere.
  - Tests and user-facing examples import `beancount_yapp` absolutely.
- Everything in this package is Plaid-related, so don't add a `plaid`
  namespace level; Plaid API code lives in top-level modules (`client.py` ...).
  Keep `beancount_yapp/__init__.py` free of heavy imports (plaid-python is slow
  to import); import from the specific module instead.
- `plaid-python` and `keyring` are core dependencies. Optional extras:
  `[fava]` (only imported inside `beancount_yapp.fava`) and `[dotenv]`
  (imported lazily in `config.py`; a missing install is ignored). Keep
  optional imports lazy so the rest of the package works without them.
- Add tests for new behavior under `tests/`. Unit tests never call the real
  Plaid API; mock it or use fixtures with no real credentials or account data.
  Only `tests/integration/` calls Plaid, and only the sandbox environment
  (forced regardless of `PLAID_ENV`); it creates a sandbox Item per session and
  removes it afterwards.
- `tests/fixtures/plaid/` holds synthetic files in exactly the shape
  `yapp download` writes; `tests/test_fixtures.py` checks each against
  plaid-python's response models, round-trips them through a mocked download,
  and compares extraction to `expected.beancount`. Regenerate that after an
  intentional change with `UPDATE_GOLDEN=1 uv run pytest tests/test_fixtures.py`
  and review the diff.
- Never commit secrets, Plaid tokens, or real financial data.
- Library code must not prompt or print; interactive behavior (getpass,
  confirmations) lives in `cli.py`. Plaid calls go through `PlaidClient`, which
  takes an injectable `PlaidApi` and `TokenStore` so tests can use
  `MagicMock`/`MemoryTokenStore` (see `tests/conftest.py`).
- Downloaded files are (nearly) raw Plaid JSON responses: one file per Plaid
  account and per response page, named
  `<YYYY-MM-DDTHHMMSSZ>.<account label>.<kind>.<page>.json` (`kind`:
  transactions, sync, investments), with added top-level `response_time` and
  `account_id`. The schema is fixed (see `export.py`); never vary names based on
  what is already on disk. Don't introduce a reshaped intermediate format.
- One importer instance per Plaid account; an importer identifies a file only
  by its `account_id`, so two importers never claim the same file. Shared logic
  lives in `importers/base.py`; subclasses differ only in how they read items.
  Importer classes are prefixed `Plaid` so they are distinguishable next to
  other importers in a user's config.
- Imported transactions carry `plaid_id` metadata; deduplication relies on it.
  All metadata the importers set is snake_case with a `plaid_` prefix
  (beancount metadata values are scalars, so nested Plaid objects are
  flattened; see `item_metadata` in `importers/base.py`).
- When adding a dependency, use `uv add` (or `uv add --optional <extra>` /
  `uv add --dev`) so `pyproject.toml` and `uv.lock` stay in sync.

## Versioning

The version is dynamic, derived from git tags by hatch-vcs. **Never hard-code a
version** in `pyproject.toml` or source. `src/beancount_yapp/_version.py` is
generated at build time and is git-ignored. Releases are cut by pushing a
`vX.Y.Z` tag.

## Git workflow

- **Branch names must be meaningful**, describing the change, e.g.
  `claude/scaffold-python-package`, `feature/plaid-transactions-sync`,
  `fix/importer-duplicate-detection`. Use lowercase kebab-case with a short
  prefix (`claude/`, `feature/`, `fix/`, `docs/`, `chore/`).
- If you are started on an auto-generated branch name (e.g. random words plus a
  hash), rename it to a descriptive name before pushing:
  `git branch -m <descriptive-name>`.
- Write commit messages with a concise imperative subject line and a body
  explaining *why* when it isn't obvious.
- Keep this file up to date when conventions, layout, or commands change.
