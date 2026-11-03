"""uv run manage.py worker — runs what the API queues: the browser agent and the
callback retries. django-tasks-db's db_worker under a shorter name; same options."""

from django_tasks_db.management.commands.db_worker import Command as DbWorkerCommand


class Command(DbWorkerCommand):
    help = "Process queued solicitudes with the browser agent and retry callbacks to BXF"
