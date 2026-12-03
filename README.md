# beancount-yapp

Yet Another Plaid Plugin for [beancount](https://github.com/beancount/beancount).

- **`beancount_yapp.plaid`** – utilities to download account and transaction data from Plaid
- **`beancount_yapp.fava`** – fava extensions to configure the plugin
- **`beancount_yapp.importers`** – [beangulp](https://github.com/beancount/beangulp) importers

## Installation

This package is not published to PyPI; install it directly from GitHub with [uv](https://docs.astral.sh/uv/):

```bash
uv add "beancount-yapp[all] @ git+https://github.com/gorlins/beancount-yapp"
```

Pin a release with `@v0.1.0` (or any tag/branch/commit) after the URL.

Optional extras:

| Extra   | Adds                          |
|---------|-------------------------------|
| `plaid` | `plaid-python` for downloads  |
| `fava`  | `fava` for the web extensions |
| `all`   | everything above              |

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
