import time

from sqlalchemy import select

from app.db import init_db, session_scope
from app.integrations.provider import get_provider_gateway
from app.integrations.remnawave import RemnawaveAPIError, RemnawaveClient
from app.models import ProviderAccount, ProviderHostMap, Subscription, User, VpnKey
from app.repositories import (
    ensure_runtime_seeded,
    get_access_bundle,
    get_active_subscription,
    list_bundle_locations,
    list_catalog_locations,
)
from app.settings import get_settings


def _serialize_location(item, status: str = "configured") -> dict:
    return {
        "key": item.key,
        "name": item.name,
        "country_code": item.country_code,
        "route_profile_code": item.route_profile_code,
        "anti_block": bool(item.is_antiblock),
        "trial_enabled": bool(item.is_trial_enabled),
        "status": status,
    }


def get_catalog_locations_state() -> list[dict]:
    init_db()
    with session_scope() as session:
        ensure_runtime_seeded(session)
        host_maps = {
            item.location_id: item
            for item in session.scalars(select(ProviderHostMap).where(ProviderHostMap.provider_backend == "remnawave")).all()
        }
        items = []
        for location in list_catalog_locations(session):
            mapped = host_maps.get(location.id)
            status = "configured"
            if mapped and mapped.payload:
                status = mapped.payload.get("status", status)
            items.append(_serialize_location(location, status=status))
        return items


def get_subscription_state(telegram_id: int) -> dict | None:
    init_db()
    with session_scope() as session:
        ensure_runtime_seeded(session)
        user = session.scalar(select(User).where(User.telegram_id == telegram_id))
        if user is None:
            return None
        subscription = get_active_subscription(session, user.id)
        if subscription is None:
            return {
                "telegram_id": telegram_id,
                "status": "none",
                "subscription": None,
                "locations": [],
            }
        bundle = get_access_bundle(session, subscription.access_bundle_code or get_settings().paid_bundle_code)
        locations = [_serialize_location(item) for item in list_bundle_locations(session, bundle.code)]
        provider_account = subscription.provider_account or session.scalar(
            select(ProviderAccount).where(
                ProviderAccount.user_id == user.id,
                ProviderAccount.provider_backend == subscription.provider_backend,
            )
        )
        key = session.scalar(select(VpnKey).where(VpnKey.subscription_id == subscription.id))
        usage = None
        if provider_account is not None:
            gateway = get_provider_gateway(subscription.provider_backend)
            usage_snapshot = gateway.sync_usage(account=provider_account)
            usage = {
                "used_bytes": usage_snapshot.used_bytes,
                "total_bytes": usage_snapshot.total_bytes,
                "expiry_timestamp": usage_snapshot.expiry_timestamp or subscription.ends_at_ts,
                "is_active": usage_snapshot.is_active,
            }
        elif key is not None:
            usage = {
                "used_bytes": int((key.extra_data or {}).get("used_bytes") or 0),
                "total_bytes": int((key.extra_data or {}).get("total_bytes") or 0),
                "expiry_timestamp": key.expiry_timestamp,
                "is_active": key.is_active,
            }
        return {
            "telegram_id": telegram_id,
            "status": subscription.status,
            "subscription": {
                "id": subscription.id,
                "provider_backend": subscription.provider_backend,
                "bundle_code": bundle.code,
                "bundle_name": bundle.name,
                "device_limit": subscription.device_limit,
                "is_trial": subscription.is_trial,
                "starts_at_ts": subscription.starts_at_ts,
                "ends_at_ts": subscription.ends_at_ts,
                "connection_url": subscription.connection_url,
            },
            "provider_account": {
                "provider_backend": provider_account.provider_backend,
                "provider_user_id": provider_account.provider_user_id,
                "provider_username": provider_account.provider_username,
                "subscription_url": provider_account.subscription_url,
                "status": provider_account.status,
            }
            if provider_account
            else None,
            "locations": locations,
            "usage": usage,
        }


def connect_subscription(telegram_id: int) -> dict:
    state = get_subscription_state(telegram_id)
    if state is None or not state.get("subscription"):
        raise ValueError("Subscription not found")
    subscription = state["subscription"]
    url = subscription.get("connection_url") or ((state.get("provider_account") or {}).get("subscription_url"))
    if not url:
        raise ValueError("Subscription URL is not available yet")
    return {
        "telegram_id": telegram_id,
        "subscription_url": url,
        "locations": state.get("locations") or [],
        "instructions": [
            "Откройте клиент, который поддерживает subscription URL.",
            "Импортируйте ссылку или отсканируйте QR.",
            "Используйте обычные локации как default, а AntiBlock только если обычные маршруты не проходят из РФ.",
        ],
    }


def sync_remnawave_resources() -> dict:
    init_db()
    settings = get_settings()
    with session_scope() as session:
        ensure_runtime_seeded(session)
        summary = {
            "provider_backend": settings.provider_backend,
            "locations_seeded": len(list_catalog_locations(session)),
            "remote_hosts_seen": 0,
            "updated_host_maps": 0,
        }
        if not settings.remnawave_enabled:
            summary["status"] = "local_seed_only"
            return summary
        client = RemnawaveClient()
        hosts = client.list_hosts()
        summary["remote_hosts_seen"] = len(hosts)
        by_host_id = {str(item.get("uuid") or item.get("id") or item.get("_id") or item.get("key") or ""): item for item in hosts}
        mappings = session.scalars(select(ProviderHostMap).where(ProviderHostMap.provider_backend == "remnawave")).all()
        for mapping in mappings:
            host = by_host_id.get(str(mapping.provider_host_id))
            if host is None and mapping.host_key:
                host = next((item for item in hosts if str(item.get("key") or item.get("remark") or "") == mapping.host_key), None)
            mapping.payload = {
                **(mapping.payload or {}),
                "remote_host": host or {},
                "status": "online" if host else "missing",
                "synced_at_ts": int(time.time()),
            }
            summary["updated_host_maps"] += 1
        summary["status"] = "ok"
        return summary


def rebuild_provider_user(telegram_id: int) -> dict:
    init_db()
    with session_scope() as session:
        ensure_runtime_seeded(session)
        user = session.scalar(select(User).where(User.telegram_id == telegram_id))
        if user is None:
            raise ValueError("User not found")
        subscription = get_active_subscription(session, user.id)
        if subscription is None:
            raise ValueError("Subscription not found")
        account = subscription.provider_account
        if account is None:
            raise ValueError("Provider account not found")
        gateway = get_provider_gateway(subscription.provider_backend)
        try:
            gateway.delete_user(account=account)
        except Exception:
            pass
        account.provider_user_id = None
        account.subscription_url = None
        account.status = "rebuilding"
        bundle = get_access_bundle(session, subscription.access_bundle_code or get_settings().paid_bundle_code)
        account = gateway.ensure_user(
            user=user,
            account=account,
            subscription=subscription,
            bundle=bundle,
            expires_at_ts=subscription.ends_at_ts,
        )
        account = gateway.assign_access_bundle(account=account, bundle=bundle)
        account = gateway.set_expiry(account=account, expires_at_ts=subscription.ends_at_ts)
        account.subscription_url = gateway.get_subscription_url(account)
        subscription.connection_url = account.subscription_url
        key = session.scalar(select(VpnKey).where(VpnKey.subscription_id == subscription.id))
        if key is not None:
            key.extra_data = {**(key.extra_data or {}), "subscription_url": account.subscription_url}
        return {
            "telegram_id": telegram_id,
            "provider_backend": subscription.provider_backend,
            "provider_user_id": account.provider_user_id,
            "subscription_url": account.subscription_url,
        }
