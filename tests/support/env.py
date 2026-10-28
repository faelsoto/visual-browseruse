import os
from contextlib import contextmanager
from unittest import mock


@contextmanager
def with_env(**variables):
    """bxf's EnvHelper#with_env: set (or blank) environment variables for the block only.
    Settings read at import time are overridden with django's override_settings instead."""
    with mock.patch.dict(os.environ, {name.upper(): value for name, value in variables.items()}):
        yield
