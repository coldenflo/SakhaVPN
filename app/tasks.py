from celery import Celery
from celery.schedules import crontab

from app.settings import get_settings

settings = get_settings()

celery_app = Celery(
    "sakhavpn",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone=settings.monthly_report_tz,
    beat_schedule={
        "sync-provider-usage": {
            "task": "app.tasks.sync_provider_usage_task",
            "schedule": 900,
        },
        "expire-subscriptions": {
            "task": "app.tasks.expire_subscriptions_task",
            "schedule": settings.expired_check_interval_seconds,
        },
        "send-renewal-reminders": {
            "task": "app.tasks.send_renewal_reminders_task",
            "schedule": settings.expired_check_interval_seconds,
        },
        "probe-antiblock-routes": {
            "task": "app.tasks.probe_antiblock_routes_task",
            "schedule": 1800,
        },
        "reconcile-provider-accounts": {
            "task": "app.tasks.reconcile_provider_accounts_task",
            "schedule": 3600,
        },
        "monthly-admin-report": {
            "task": "app.tasks.generate_monthly_report_task",
            "schedule": crontab(day_of_month=1, hour=10, minute=5),
        },
    },
)


@celery_app.task(name="app.tasks.fulfill_paid_order_task")
def fulfill_paid_order_task(order_id: str):
    import asyncio

    from app.services.provisioning import fulfill_order

    return asyncio.run(fulfill_order(order_id))


@celery_app.task(name="app.tasks.disable_old_key_task")
def disable_old_key_task(key_uuid: str):
    from app.services.provisioning import disable_key

    return disable_key(key_uuid)


@celery_app.task(name="app.tasks.expire_subscriptions_task")
def expire_subscriptions_task():
    import asyncio

    from app.services.provisioning import check_expiring_keys

    return asyncio.run(check_expiring_keys())


@celery_app.task(name="app.tasks.send_renewal_reminders_task")
def send_renewal_reminders_task():
    import asyncio

    from app.services.provisioning import check_expiring_keys

    return asyncio.run(check_expiring_keys())


@celery_app.task(name="app.tasks.check_expiring_keys_task")
def check_expiring_keys_task():
    return expire_subscriptions_task()


@celery_app.task(name="app.tasks.sync_provider_usage_task")
def sync_provider_usage_task():
    from app.services.provisioning import sync_provider_usage

    return sync_provider_usage()


@celery_app.task(name="app.tasks.reconcile_provider_accounts_task")
def reconcile_provider_accounts_task():
    from app.services.provisioning import reconcile_provider_accounts

    return reconcile_provider_accounts()


@celery_app.task(name="app.tasks.probe_antiblock_routes_task")
def probe_antiblock_routes_task():
    from app.services.provisioning import probe_antiblock_routes

    return probe_antiblock_routes()


@celery_app.task(name="app.tasks.generate_monthly_report_task")
def generate_monthly_report_task():
    import asyncio
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from app.integrations.telegram import send_text
    from app.services.reports import build_monthly_admin_report, save_monthly_report

    now = datetime.now(ZoneInfo(settings.monthly_report_tz))
    month_key = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    report_text, report_json = build_monthly_admin_report(month_key, settings.monthly_report_tz)
    txt_path, json_path = save_monthly_report(month_key, report_text, report_json)
    for admin_id in settings.admin_telegram_ids:
        asyncio.run(send_text(admin_id, report_text))
    return {"txt_path": txt_path, "json_path": json_path}
