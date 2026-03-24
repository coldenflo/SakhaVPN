import time
import uuid
from datetime import datetime, timedelta, timezone

from dateutil.relativedelta import relativedelta
from sqlalchemy import select

from app.catalog import PLAN_NAME, PLAN_TIER_ID
from app.db import init_db, session_scope
from app.integrations.provider import ProviderUsage, get_provider_gateway
from app.integrations.telegram import send_subscription_message, send_text
from app.models import Order, Referral, Subscription, User, VpnKey
from app.repositories import (
    add_ledger_entry,
    ensure_provider_account,
    ensure_runtime_seeded,
    ensure_user,
    get_access_bundle,
    get_active_subscription,
    list_bundle_locations,
)
from app.settings import get_settings


def _compute_period_end(start_ts: int, *, months: int = 0, days: int = 0) -> int:
    start_dt = datetime.fromtimestamp(start_ts, timezone.utc)
    end_dt = start_dt
    if months:
        end_dt = end_dt + relativedelta(months=months)
    if days:
        end_dt = end_dt + timedelta(days=days)
    return int(end_dt.timestamp())


def _ensure_compat_key(session, *, user: User, subscription: Subscription, provider_payload: dict, is_trial: bool) -> VpnKey:
    item = None
    if subscription.key_uuid:
        item = session.scalar(select(VpnKey).where(VpnKey.key_uuid == subscription.key_uuid))
    if item is None and subscription.id:
        item = session.scalar(select(VpnKey).where(VpnKey.subscription_id == subscription.id))

    provider_backend = subscription.provider_backend
    provider_key_uuid = provider_payload.get("key_uuid") or provider_payload.get("provider_user_id") or f"sub-{uuid.uuid4()}"
    email = provider_payload.get("email") or provider_payload.get("provider_username") or f"tg-{user.telegram_id}"
    server_key = provider_payload.get("server_key") or provider_backend
    extra_data = {
        "provider_backend": provider_backend,
        "subscription_url": provider_payload.get("subscription_url"),
        "device_limit": subscription.device_limit,
        "access_bundle_code": subscription.access_bundle_code,
    }

    if item is None:
        item = VpnKey(
            key_uuid=provider_key_uuid,
            user_id=user.id,
            subscription_id=subscription.id,
            server_key=server_key,
            email=email,
            tier_id="trial" if is_trial else PLAN_TIER_ID,
            is_active=subscription.status == "active",
            is_test=is_trial,
            created_at_ts=subscription.starts_at_ts,
            expiry_timestamp=subscription.ends_at_ts,
            reminders_sent=[],
            extra_data=extra_data,
        )
        session.add(item)
    else:
        item.subscription_id = subscription.id
        item.user_id = user.id
        item.server_key = server_key
        item.email = email
        item.tier_id = "trial" if is_trial else PLAN_TIER_ID
        item.is_active = subscription.status == "active"
        item.is_test = is_trial
        item.expiry_timestamp = subscription.ends_at_ts
        item.extra_data = {**(item.extra_data or {}), **extra_data}
    session.flush()
    subscription.key_uuid = item.key_uuid
    return item


def _subscription_result(order: Order, subscription: Subscription, compat_key: VpnKey, location_names: list[str]) -> dict:
    return {
        "order_id": order.id,
        "chat_id": order.chat_id,
        "subscription_id": subscription.id,
        "subscription_url": subscription.connection_url,
        "locations": location_names,
        "provider_backend": subscription.provider_backend,
        "server_key": compat_key.server_key,
        "key_uuid": compat_key.key_uuid,
        "email": compat_key.email,
        "plan_label": f"{PLAN_NAME} - {order.duration_months} мес.",
    }


def _activate_subscription(session, order: Order, *, trial_days: int | None = None) -> dict:
    settings = get_settings()
    user = session.get(User, order.user_id)
    if user is None:
        raise ValueError("User not found")

    ensure_runtime_seeded(session)
    latest_subscription = get_active_subscription(session, user.id)
    if latest_subscription and latest_subscription.status == "active":
        latest_subscription.status = "extended" if order.order_type == "renew" else "superseded"

    bundle_code = order.access_bundle_code or (settings.trial_bundle_code if order.order_type == "trial" else settings.paid_bundle_code)
    bundle = get_access_bundle(session, bundle_code)
    provider_account = ensure_provider_account(session, user.id, order.provider_backend or settings.provider_backend)
    now_ts = int(time.time())
    start_ts = now_ts
    if latest_subscription and latest_subscription.ends_at_ts and latest_subscription.ends_at_ts > now_ts:
        start_ts = latest_subscription.ends_at_ts
    if order.order_type == "renew" and latest_subscription and latest_subscription.ends_at_ts:
        start_ts = max(now_ts, latest_subscription.ends_at_ts)

    if trial_days is not None:
        end_ts = _compute_period_end(start_ts, days=trial_days)
    else:
        end_ts = _compute_period_end(start_ts, months=order.duration_months)

    subscription = Subscription(
        order_id=order.id,
        user_id=user.id,
        provider_account_id=provider_account.id,
        key_uuid=order.key_uuid,
        duration_months=order.duration_months,
        starts_at_ts=start_ts,
        ends_at_ts=end_ts,
        status="active",
        provider_backend=order.provider_backend or settings.provider_backend,
        access_bundle_code=bundle.code,
        device_limit=order.device_limit or bundle.device_limit,
        is_trial=order.order_type == "trial",
        metadata_json={"order_type": order.order_type, "server_key": order.server_key},
    )
    session.add(subscription)
    session.flush()

    gateway = get_provider_gateway(subscription.provider_backend)
    provider_account = gateway.ensure_user(
        user=user,
        account=provider_account,
        subscription=subscription,
        bundle=bundle,
        expires_at_ts=end_ts,
    )
    provider_account = gateway.assign_access_bundle(account=provider_account, bundle=bundle)
    provider_account = gateway.set_expiry(account=provider_account, expires_at_ts=end_ts)
    provider_account.subscription_url = gateway.get_subscription_url(provider_account)
    subscription.provider_account_id = provider_account.id
    subscription.connection_url = provider_account.subscription_url
    compat_key = _ensure_compat_key(
        session,
        user=user,
        subscription=subscription,
        provider_payload={
            "provider_user_id": provider_account.provider_user_id,
            "provider_username": provider_account.provider_username,
            "subscription_url": provider_account.subscription_url,
            **(provider_account.payload or {}),
        },
        is_trial=subscription.is_trial,
    )

    location_names = [item.name for item in list_bundle_locations(session, bundle.code)]
    add_ledger_entry(
        session,
        {
            "type": "trial" if subscription.is_trial else ("renew" if order.order_type == "renew" else "subscription"),
            "request_id": order.id,
            "user_id": user.telegram_id,
            "username": user.username,
            "tier_id": compat_key.tier_id,
            "duration_months": order.duration_months,
            "server_key": compat_key.server_key,
            "amount_rub": order.amount_rub,
            "client_uuid": compat_key.key_uuid,
            "email": compat_key.email,
            "provider_backend": subscription.provider_backend,
            "access_bundle_code": subscription.access_bundle_code,
            "device_limit": subscription.device_limit,
            "locations": location_names,
        },
    )
    _apply_referral_bonus(session, user.telegram_id)
    return _subscription_result(order, subscription, compat_key, location_names)


async def fulfill_order(order_id: str) -> dict:
    init_db()
    with session_scope() as session:
        order = session.get(Order, order_id)
        if order is None:
            raise ValueError("Order not found")
        if order.status == "fulfilled":
            return {"order_id": order.id, "status": order.status}
        result = _activate_subscription(session, order)
        order.status = "fulfilled"
        order.fulfilled_at_ts = int(time.time())
        session.flush()

    if result.get("chat_id") and result.get("subscription_url"):
        await send_subscription_message(
            chat_id=result["chat_id"],
            subscription_url=result["subscription_url"],
            plan_label=result.get("plan_label", PLAN_NAME),
            locations=result.get("locations") or [],
        )
    elif result.get("chat_id") and result.get("text"):
        await send_text(result["chat_id"], result["text"])
    return result


def create_trial_subscription(telegram_id: int, username: str | None, first_name: str | None, chat_id: int) -> dict:
    settings = get_settings()
    init_db()
    with session_scope() as session:
        ensure_runtime_seeded(session)
        user = ensure_user(session, telegram_id, username=username, first_name=first_name)
        order = Order(
            id=str(uuid.uuid4()),
            user_id=user.id,
            chat_id=chat_id,
            server_key=None,
            key_uuid=None,
            order_type="trial",
            duration_months=0,
            amount_rub=0,
            status="fulfilled",
            payment_provider=None,
            provider_status="trial",
            provider_backend=settings.provider_backend,
            access_bundle_code=settings.trial_bundle_code,
            device_limit=settings.trial_device_limit,
            created_at_ts=int(time.time()),
            fulfilled_at_ts=int(time.time()),
            source="telegram",
            metadata_json={"trial_days": settings.test_period_duration_days},
        )
        session.add(order)
        session.flush()
        result = _activate_subscription(session, order, trial_days=settings.test_period_duration_days)
        result["order_id"] = order.id
        session.flush()
        return result


def _apply_referral_bonus(session, user_telegram_id: int) -> None:
    settings = get_settings()
    referral = session.scalar(select(Referral).where(Referral.invited_telegram_id == int(user_telegram_id)))
    if referral is None or referral.has_purchased:
        return
    referral.has_purchased = True
    if referral.bonus_applied:
        return
    referrer = session.scalar(select(User).where(User.telegram_id == referral.referrer_telegram_id))
    if referrer is None:
        return
    latest_subscription = get_active_subscription(session, referrer.id)
    if latest_subscription is None or not latest_subscription.ends_at_ts:
        return
    latest_subscription.ends_at_ts += settings.referral_bonus_days * 86400
    provider_account = latest_subscription.provider_account
    if provider_account is not None:
        gateway = get_provider_gateway(latest_subscription.provider_backend)
        gateway.set_expiry(account=provider_account, expires_at_ts=latest_subscription.ends_at_ts)
    compat_key = session.scalar(select(VpnKey).where(VpnKey.subscription_id == latest_subscription.id))
    if compat_key is not None:
        compat_key.expiry_timestamp = latest_subscription.ends_at_ts
    referral.bonus_applied = True
    add_ledger_entry(
        session,
        {
            "type": "referral_bonus",
            "user_id": referrer.telegram_id,
            "server_key": compat_key.server_key if compat_key else None,
            "client_uuid": compat_key.key_uuid if compat_key else None,
            "email": compat_key.email if compat_key else None,
            "duration_months": 0,
            "bonus_days": settings.referral_bonus_days,
        },
    )


def _get_key_and_subscription(session, key_uuid: str) -> tuple[VpnKey, Subscription | None]:
    key = session.scalar(select(VpnKey).where(VpnKey.key_uuid == key_uuid))
    if key is None:
        raise ValueError("Key not found")
    subscription = None
    if key.subscription_id:
        subscription = session.get(Subscription, key.subscription_id)
    return key, subscription


def disable_key(key_uuid: str) -> dict:
    init_db()
    with session_scope() as session:
        key, subscription = _get_key_and_subscription(session, key_uuid)
        if subscription and subscription.provider_account:
            gateway = get_provider_gateway(subscription.provider_backend)
            gateway.suspend_user(account=subscription.provider_account)
            subscription.status = "disabled"
        key.is_active = False
        return {"uuid": key_uuid, "status": "disabled"}


def extend_key(key_uuid: str, days: int) -> dict:
    init_db()
    with session_scope() as session:
        key, subscription = _get_key_and_subscription(session, key_uuid)
        if subscription is None or subscription.provider_account is None:
            raise RuntimeError("Subscription is missing for key")
        subscription.ends_at_ts += days * 86400
        gateway = get_provider_gateway(subscription.provider_backend)
        gateway.set_expiry(account=subscription.provider_account, expires_at_ts=subscription.ends_at_ts)
        key.expiry_timestamp = subscription.ends_at_ts
        return {"uuid": key_uuid, "status": "extended", "days": days, "expiry_timestamp": key.expiry_timestamp}


def migrate_key(key_uuid: str, target_server_key: str) -> dict:
    init_db()
    with session_scope() as session:
        key, subscription = _get_key_and_subscription(session, key_uuid)
        if subscription and subscription.provider_backend == "remnawave":
            raise ValueError("Per-key migration is not supported for Remnawave subscriptions")
        payload = dict(key.extra_data or {})
        payload["server_key"] = target_server_key
        key.server_key = target_server_key
        key.extra_data = payload
        return {"old_uuid": key.key_uuid, "new_uuid": key.key_uuid, "target_server_key": target_server_key, "status": "shim_only"}


async def check_expiring_keys() -> dict:
    settings = get_settings()
    init_db()
    now_ts = int(time.time())
    reminders = 0
    disabled = 0
    with session_scope() as session:
        subscriptions = session.scalars(
            select(Subscription)
            .where(Subscription.status.in_(["active", "extended", "superseded"]))
            .order_by(Subscription.ends_at_ts.asc())
        ).all()
        users = {item.id: item for item in session.scalars(select(User)).all()}
        keys_by_subscription = {
            item.subscription_id: item
            for item in session.scalars(select(VpnKey).where(VpnKey.subscription_id.is_not(None))).all()
        }

        for subscription in subscriptions:
            user = users.get(subscription.user_id)
            key = keys_by_subscription.get(subscription.id)
            if user is None:
                continue
            time_left = int(subscription.ends_at_ts or 0) - now_ts
            if subscription.ends_at_ts and time_left < 0:
                if subscription.provider_account is not None and subscription.status != "expired":
                    gateway = get_provider_gateway(subscription.provider_backend)
                    gateway.suspend_user(account=subscription.provider_account)
                subscription.status = "expired"
                if key is not None:
                    key.is_active = False
                    key.expired_at = key.expired_at or now_ts
                disabled += 1
                continue

            if subscription.is_trial or key is None:
                continue

            if key.reminders_sent is None:
                key.reminders_sent = []
            for notice_days in settings.renewal_notice_days:
                notice_days = int(notice_days)
                if time_left <= notice_days * 86400 and notice_days not in key.reminders_sent:
                    await send_text(
                        user.telegram_id,
                        f"⚠️ {PLAN_NAME} истекает через {notice_days} дней. Продлите доступ заранее.",
                    )
                    key.reminders_sent = list(key.reminders_sent) + [notice_days]
                    reminders += 1
    return {"reminders": reminders, "disabled": disabled}


def sync_provider_usage() -> dict:
    init_db()
    synced = 0
    with session_scope() as session:
        subscriptions = session.scalars(select(Subscription).where(Subscription.status == "active")).all()
        for subscription in subscriptions:
            if subscription.provider_account is None:
                continue
            gateway = get_provider_gateway(subscription.provider_backend)
            usage = gateway.sync_usage(account=subscription.provider_account)
            compat_key = session.scalar(select(VpnKey).where(VpnKey.subscription_id == subscription.id))
            if compat_key is not None:
                compat_key.expiry_timestamp = usage.expiry_timestamp or compat_key.expiry_timestamp
                compat_key.is_active = usage.is_active
                compat_key.extra_data = {
                    **(compat_key.extra_data or {}),
                    "used_bytes": usage.used_bytes,
                    "total_bytes": usage.total_bytes,
                }
            synced += 1
    return {"synced": synced}


def reconcile_provider_accounts() -> dict:
    init_db()
    reconciled = 0
    with session_scope() as session:
        accounts = session.scalars(select(User, Subscription).join(Subscription, Subscription.user_id == User.id)).all()
        for user, subscription in accounts:
            if subscription.provider_account is None:
                continue
            gateway = get_provider_gateway(subscription.provider_backend)
            usage = gateway.sync_usage(account=subscription.provider_account)
            subscription.connection_url = gateway.get_subscription_url(subscription.provider_account)
            compat_key = session.scalar(select(VpnKey).where(VpnKey.subscription_id == subscription.id))
            if compat_key is not None:
                compat_key.expiry_timestamp = usage.expiry_timestamp or compat_key.expiry_timestamp
                compat_key.extra_data = {
                    **(compat_key.extra_data or {}),
                    "subscription_url": subscription.connection_url,
                }
            reconciled += 1
    return {"reconciled": reconciled}


def probe_antiblock_routes() -> dict:
    init_db()
    with session_scope() as session:
        antiblock = [
            item.name
            for item in session.scalars(select(Subscription)).all()
            if item.access_bundle_code and "antiblock" in item.access_bundle_code
        ]
    return {"antiblock_subscriptions": len(antiblock)}
