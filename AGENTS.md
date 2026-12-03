# AGENTS.md

Guidance for AI coding agents (and humans) working in this repository.

## Project overview

`beancount-yapp` ("Yet Another Plaid Plugin") is a Python package for
[beancount](https://github.com/beancount/beancount) v3. It has three parts:

| Subpackage                  | Purpose                                              | Extra     |
|-----------------------------|------------------------------------------------------|-----------|
| `beancount_yapp.plaid`      | Download account/transaction data from Plaid         | `[plaid]` |
| `beancount_yapp.fava`       | Fava extensions for configuring the plugin           | `[fava]`  |
| `beancount_yapp.importers`  | beangulp importers for the downloaded data           | (core)    |

It is **not published to PyPI**; users install it directly from GitHub with
`uv add "beancount-yapp[all] @ git+https://github.com/gorlins/beancount-yapp"`.

## Layout

```
src/beancount_yapp/   package source (src layout)
tests/                pytest tests
pyproject.toml        metadata, deps, tool config (hatchling + hatch-vcs)
uv.lock               committed lockfile
```

## Development commands

Use `uv` for everything; do not use bare `pip`.

```bash
uv sync --all-extras              # install package + all extras + dev group
uv run pytest                     # tests
uv run ruff check .               # lint
uv run ruff format .              # format
uv run mypy src                   # type check (strict)
```

All four checks must pass before committing; CI (`.github/workflows/ci.yml`)
runs them on Python 3.10–3.13.

## Conventions

- Python >= 3.10. Full type hints; mypy runs in strict mode.
- Optional third-party dependencies (`plaid-python`, `fava`) belong in their
  extra, and must only be imported inside the subpackage that needs them so the
  core package and importers work without them.
- Add tests for new behavior under `tests/`. Never call the real Plaid API in
  tests; mock it or use recorded fixtures with no real credentials or account data.
- Never commit secrets, Plaid tokens, or real financial data.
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
