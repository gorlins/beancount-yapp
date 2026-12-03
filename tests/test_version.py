import beancount_yapp


def test_version_is_set() -> None:
    assert isinstance(beancount_yapp.__version__, str)
    assert beancount_yapp.__version__
