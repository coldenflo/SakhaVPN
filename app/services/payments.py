import time

from sqlalchemy import select

from app.db import init_db, session_scope
from app.integrations.yookassa import YooKassaClient, is_valid_notification_ip
from app.models import Order
from app.repositories import mark_webhook_processed
from app.tasks import fulfill_paid_order_task


def handle_yookassa_webhook(payload: dict, remote_ip: str | None) -> dict:
    if not is_valid_notification_ip(remote_ip):
        raise PermissionError("Unexpected YooKassa notification IP")
    if payload.get("type") != "notification":
        raise ValueError("Invalid notification type")
    event_type = payload.get("event") or "unknown"
    obj = payload.get("object") or {}
    payment_id = obj.get("id")
    if not payment_id:
        raise ValueError("Payment id missing")

    init_db()
    with session_scope() as session:
        dedupe_key = f"yookassa:{event_type}:{payment_id}"
        if not mark_webhook_processed(session, "yookassa", event_type, payment_id, dedupe_key, payload):
            return {"status": "duplicate", "payment_id": payment_id}
        order = session.scalar(select(Order).where(Order.payment_id == payment_id))
        if order is None:
            meta = obj.get("metadata") or {}
            if meta.get("order_id"):
                order = session.get(Order, meta["order_id"])
        if order is None:
            raise ValueError("Order not found for payment")
        client = YooKassaClient()
        actual_payment = client.fetch_payment(payment_id)
        order.provider_payload = actual_payment
        order.provider_status = actual_payment.get("status")
        order.payment_id = payment_id
        if actual_payment.get("paid"):
            order.status = "paid"
            order.paid_at_ts = int(time.time())
            fulfill_paid_order_task.delay(order.id)
        session.flush()
        return {"status": order.status, "payment_id": payment_id, "order_id": order.id}

