"""Settings for the facturación API (HTTP endpoint + task worker).

Everything comes from the environment: .env in development, .env.test under
pytest (see config/settings_test.py and .env.example). Credentials the service
cannot run without are enforced by system checks (solicitudes/checks.py).
"""

import os
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

ENVIRONMENT = os.environ.get("DJANGO_ENV", "development")
# Under test, .env.test wins over whatever the shell exports (e.g. a real OPENAI_API_KEY).
load_dotenv(BASE_DIR / (".env.test" if ENVIRONMENT == "test" else ".env"), override=ENVIRONMENT == "test")

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
DEBUG = os.environ.get("DJANGO_DEBUG", "").strip() == "1"
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_tasks_db",
    "solicitudes",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# DATABASE_URL (e.g. postgres://...) in production; SQLite next to the code otherwise.
DATABASES = {"default": dj_database_url.config(default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Tasks live in the database; `manage.py worker` runs them (one at a time, so
# two agents never fight over the same Chrome profile).
TASKS = {"default": {"BACKEND": "django_tasks_db.DatabaseBackend"}}

LANGUAGE_CODE = "es-mx"
TIME_ZONE = "America/Mexico_City"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    # browser-use configures the root logger too; don't print our lines twice
    "loggers": {"solicitudes": {"handlers": ["console"], "level": "INFO", "propagate": False}},
}

# --- Facturación API (contract: bxf facturacion-tickets.md §7) -------------------

# BXF authenticates with `Authorization: Bearer <key>`; the same value as its FACTURACION_API_KEY.
FACTURACION_API_KEY = os.environ.get("FACTURACION_API_KEY", "")
# Signs every callback to BXF (X-Facturacion-Signature); the same value as its FACTURACION_WEBHOOK_SECRET.
FACTURACION_WEBHOOK_SECRET = os.environ.get("FACTURACION_WEBHOOK_SECRET", "")

INVOICE_MODEL = os.environ.get("INVOICE_MODEL") or "gpt-5.4"
INVOICE_FALLBACK_MODEL = os.environ.get("INVOICE_FALLBACK_MODEL") or "gpt-5.4-mini"
TRANSCRIBE_MODEL = os.environ.get("TICKET_TRANSCRIBE_MODEL") or INVOICE_MODEL
# Same switch as the CLI: empty shows the browser, any value runs headless.
HEADLESS = bool(os.environ.get("HEADLESS", "").strip())
GUIDES_DIR = BASE_DIR / "guides"
BROWSER_PROFILES_DIR = os.environ.get("BROWSER_PROFILES_DIR") or "~/.config/browseruse/profiles"
