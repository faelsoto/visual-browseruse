#!/usr/bin/env python
"""Django's command-line utility for the facturación API.

    uv run manage.py migrate
    uv run manage.py runserver          # POST /v1/solicitudes, /admin
    uv run manage.py db_worker          # runs the agent and delivers callbacks
"""

import os
import sys


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
