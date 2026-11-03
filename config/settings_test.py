"""pytest settings: load .env.test and keep enqueued tasks in memory, so a test
runs them explicitly (tests/support/tasks.py) the way Rails' perform_enqueued_jobs does."""

import os

os.environ["DJANGO_ENV"] = "test"

from config.settings import *  # noqa: E402,F403

# "database" is the real backend, for the test that runs `manage.py worker`
TASKS = {
    "default": {"BACKEND": "django.tasks.backends.dummy.DummyBackend"},
    "database": {"BACKEND": "django_tasks_db.DatabaseBackend"},
}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
