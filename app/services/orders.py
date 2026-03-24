import secrets
import time
import uuid

from sqlalchemy import select

from app.catalog import PLAN_CODE, get_plan_option
from app.db import init_db, session_scope
from app.integrations.yookassa import YooKassaClient
from app.models import Order, Subscription, User, VpnKey
from app.repositories import ensure_runtime_seeded, ensure_user, get_active_subscription, get_plan
from app.settings import get_settings


def create_order(
    user_id: int,
    username: str | None,
    first_name: str | None,
    chat_id: int,
    server_key: str | None,
    duration_months: int,
    order_type: str = "purchase",
    key_uuid: str | None = None,
    source: str = "telegram",
    access_bundle_code: str | None = None,
    provider_backend: str | None = None,
    device_limit: int | None = None,
) -> Order:
    settings = get_settings()
    init_db()
    with session_scope() as session:
        ensure_runtime_seeded(session)
        user = ensure_user(session, user_id, username=username, first_name=first_name)
        if order_type == "renew" and key_uuid:
            key = session.scalar(select(VpnKey).where(VpnKey.key_uuid == key_uuid))
            if key is None:
                raise ValueError("Key not found for renewal")
        active_subscription = get_active_subscription(session, user.id)
        bundle_code = access_bundle_code or (
            active_subscription.access_bundle_code if active_subscription and active_subscription.access_bundle_code else settings.paid_bundle_code
        )
        selected_provider = provider_backend or (
            active_subscription.provider_backend if active_subscription and active_subscription.provider_backend else settings.provider_backend
        )
        device_limit = int(
            device_limit
            or (active_subscription.device_limit if active_subscription and active_subscription.device_limit else settings.paid_device_limit)
        )
        plan = get_plan(session, duration_months)
        order_id = str(uuid.uuid4())
        item = Order(
            id=order_id,
            user_id=user.id,
            chat_id=chat_id,
            server_key=server_key,
            key_uuid=key_uuid,
            order_type=order_type,
            duration_months=duration_months,
            amount_rub=plan.price_rub,
            status="pending_payment",
            payment_provider="yookassa",
            provider_backend=selected_provider,
            access_bundle_code=bundle_code,
            device_limit=device_limit,
            idempotency_key=secrets.token_hex(16),
            created_at_ts=int(time.time()),
            source=source,
            metadata_json={"plan_code": PLAN_CODE},
        )
        session.add(item)
        session.flush()
        _create_yookassa_payment(session, item)
        session.flush()
        session.expunge(item)
        return item


def _create_yookassa_payment(session, order: Order) -> None:
    settings = get_settings()
    if not settings.yookassa_shop_id or not settings.yookassa_secret_key:
        order.payment_url = None
        order.provider_status = "disabled"
        return
    client = YooKassaClient()
    option = get_plan_option(order.duration_months)
    description = f"SakhaVPN {order.order_type} {option.duration_months}m order={order.id}"
    payload = client.create_payment(
        amount_rub=order.amount_rub,
        description=description,
        metadata={
            "order_id": order.id,
            "order_type": order.order_type,
            "duration_months": order.duration_months,
            "server_key": order.server_key,
            "key_uuid": order.key_uuid or "",
            "user_id": order.user_id,
            "provider_backend": order.provider_backend,
            "access_bundle_code": order.access_bundle_code,
            "device_limit": order.device_limit,
        },
    )
    order.payment_id = payload.get("id")
    order.provider_status = payload.get("status")
    order.payment_url = ((payload.get("confirmation") or {}).get("confirmation_url"))
    order.provider_payload = payload


def list_orders(limit: int = 100) -> list[Order]:
    init_db()
    with session_scope() as session:
        items = session.scalars(select(Order).order_by(Order.created_at_ts.desc()).limit(limit)).all()
        for item in items:
            session.expunge(item)
        return items


def get_order(order_id: str) -> Order | None:
    init_db()
    with session_scope() as session:
        item = session.get(Order, order_id)
        if item is None:
            return None
        session.expunge(item)
        return item


def retry_payment(order_id: str) -> Order:
    init_db()
    with session_scope() as session:
        order = session.get(Order, order_id)
        if order is None:
            raise ValueError("Order not found")
        _create_yookassa_payment(session, order)
        session.flush()
        session.expunge(order)
        return order
