import os
from urllib.parse import urlparse

import pytest

DISPOSABLE_SUFFIXES = ("_v2", "_test")


def pytest_configure(config):
    url = os.environ.get("CONTINUUM_TEST_DATABASE_URL")
    if url and not urlparse(url).path.endswith(DISPOSABLE_SUFFIXES):
        raise pytest.UsageError(
            f"Database tests write and delete rows. Point CONTINUUM_TEST_DATABASE_URL at a database "
            f"whose name ends in {' or '.join(DISPOSABLE_SUFFIXES)}."
        )
