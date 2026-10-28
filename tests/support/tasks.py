"""Tasks enqueued on the test DummyBackend, run on demand like Rails' perform_enqueued_jobs."""

from django.tasks import default_task_backend
from django.utils import timezone


def enqueued_tasks():
    """(task name, args, run_after) of every task waiting to run, in enqueue order."""
    return [(result.task.name, list(result.args), result.task.run_after) for result in default_task_backend.results]


def perform_enqueued_tasks():
    """Run the enqueued tasks that are due, and the due ones they enqueue, until
    none is left. Scheduled retries need a time travel first."""
    while True:
        due = [r for r in default_task_backend.results if r.task.run_after is None or r.task.run_after <= timezone.now()]
        if not due:
            return
        for result in due:
            default_task_backend.results.remove(result)
            result.task.call(*result.args, **result.kwargs)
