"""beancount-yapp: Yet Another Plaid Plugin for beancount."""

try:
    from beancount_yapp._version import __version__
except ImportError:  # pragma: no cover - only when running from an unbuilt checkout
    from importlib.metadata import PackageNotFoundError, version

    try:
        __version__ = version("beancount-yapp")
    except PackageNotFoundError:
        __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
