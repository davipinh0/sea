import os

from celery import Celery

broker_url = os.environ.get("CELERY_BROKER_URL", "redis://redis:6379/0")
result_backend = os.environ.get("CELERY_RESULT_BACKEND", "redis://redis:6379/0")

celery_app = Celery(
    "sea",
    broker=broker_url,
    backend=result_backend,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
)

celery_app.conf.beat_schedule = {
    "cleanup-login-attempts-every-15-min": {
        "task": "jobs.cleanup_tasks.cleanup_login_attempts",
        "schedule": 15 * 60.0,
    },
    "cleanup-webhook-deliveries-every-6-hours": {
        "task": "jobs.cleanup_tasks.cleanup_webhook_deliveries",
        "schedule": 6 * 3600.0,
    },
    "cleanup-expired-webhook-secrets-every-hour": {
        "task": "jobs.cleanup_tasks.cleanup_expired_webhook_secrets",
        "schedule": 3600.0,
    },
    "cleanup-inbound-source-payload-daily": {
        "task": "jobs.cleanup_tasks.cleanup_inbound_source_payload",
        "schedule": 24 * 3600.0,
    },
    "cleanup-dockd-idempotency-daily": {
        "task": "jobs.cleanup_tasks.cleanup_dockd_idempotency",
        "schedule": 24 * 3600.0,
    },
}

celery_app.autodiscover_tasks(["jobs"], related_name="sync_tasks")
celery_app.autodiscover_tasks(["jobs"], related_name="cleanup_tasks")
celery_app.autodiscover_tasks(["jobs"], related_name="notification_tasks")

import connectors.example  # noqa: E402, F401
