import time

from sqlalchemy import delete, select

from app.catalog import PLAN_CODE, PLAN_NAME, PLAN_PRICES_RUB
from app.models import (
    AccessBundle,
    AccessBundleLocation,
    LedgerEntry,
    Location,
    Order,
    Plan,
    ProviderAccount,
    ProviderHostMap,
    Referral,
    RouteProfile,
    Server,
    Subscription,
    User,
    VpnKey,
    WebhookEvent,
)
from app.settings import get_settings


def ensure_user(session, telegram_id: int, username: str | None = None, first_name: str | None = None) -> User:
    user = session.scalar(select(User).where(User.telegram_id == int(telegram_id)))
    if user is None:
        user = User(telegram_id=int(telegram_id), username=username, first_name=first_name)
        session.add(user)
        session.flush()
    else:
        if username is not None:
            user.username = username
        if first_name is not None:
            user.first_name = first_name
    return user


def ensure_servers_seeded(session) -> None:
    settings = get_settings()
    changed = False
    for key, conf in (settings.servers or {}).items():
        existing = session.scalar(select(Server).where(Server.key == key))
        if existing is None:
            session.add(
                Server(
                    key=key,
                    name=conf.get("name", key),
                    panel_url=conf.get("panel_url", ""),
                    base_path=conf.get("base_path", ""),
                    username=conf.get("username"),
                    password=conf.get("password"),
                    inbound_id=int(conf.get("inbound_id") or 1),
                    enabled=bool(conf.get("enabled", True)),
                    insecure_ssl=bool(conf.get("insecure_ssl", False)),
                )
            )
            changed = True
    if changed:
        session.flush()


def ensure_plans_seeded(session) -> None:
    changed = False
    for duration_months, price_rub in PLAN_PRICES_RUB.items():
        existing = session.scalar(select(Plan).where(Plan.code == PLAN_CODE, Plan.duration_months == duration_months))
        if existing is None:
            session.add(
                Plan(
                    code=PLAN_CODE,
                    name=PLAN_NAME,
                    duration_months=duration_months,
                    price_rub=price_rub,
                    data_limit_gb=0,
                    is_active=True,
                )
            )
            changed = True
    if changed:
        session.flush()


def ensure_route_profiles_seeded(session) -> None:
    changed = False
    for item in get_settings().remnawave_route_profiles:
        existing = session.scalar(select(RouteProfile).where(RouteProfile.code == item["code"]))
        if existing is None:
            session.add(
                RouteProfile(
                    code=item["code"],
                    name=item.get("name", item["code"]),
                    routing_mode=item.get("routing_mode", "direct"),
                    entry_country=item.get("entry_country"),
                    egress_country=item.get("egress_country"),
                    is_antiblock=bool(item.get("is_antiblock", False)),
                    payload={k: v for k, v in item.items() if k not in {"code", "name", "routing_mode", "entry_country", "egress_country", "is_antiblock"}},
                )
            )
            changed = True
    if changed:
        session.flush()


def ensure_locations_seeded(session) -> None:
    changed = False
    for item in get_settings().remnawave_location_catalog:
        existing = session.scalar(select(Location).where(Location.key == item["key"]))
        if existing is None:
            session.add(
                Location(
                    key=item["key"],
                    name=item.get("name", item["key"]),
                    country_code=item.get("country_code"),
                    route_profile_code=item.get("route_profile_code", "standard-direct"),
                    provider_backend=item.get("provider_backend", "remnawave"),
                    is_active=bool(item.get("is_active", True)),
                    is_trial_enabled=bool(item.get("is_trial_enabled", False)),
                    is_antiblock=bool(item.get("is_antiblock", False)),
                    sort_order=int(item.get("sort_order", 100)),
                    description=item.get("description"),
                    payload={k: v for k, v in item.items() if k not in {"key", "name", "country_code", "route_profile_code", "provider_backend", "is_active", "is_trial_enabled", "is_antiblock", "sort_order", "description"}},
                )
            )
            changed = True
    if changed:
        session.flush()


def ensure_access_bundles_seeded(session) -> None:
    ensure_locations_seeded(session)
    changed = False
    for item in get_settings().remnawave_access_bundles:
        bundle = session.scalar(select(AccessBundle).where(AccessBundle.code == item["code"]))
        if bundle is None:
            bundle = AccessBundle(
                code=item["code"],
                name=item.get("name", item["code"]),
                description=item.get("description"),
                is_trial=bool(item.get("is_trial", False)),
                is_active=bool(item.get("is_active", True)),
                device_limit=int(item.get("device_limit", 1)),
                payload={k: v for k, v in item.items() if k not in {"code", "name", "description", "is_trial", "is_active", "device_limit", "location_keys"}},
            )
            session.add(bundle)
            session.flush()
            changed = True
        desired_location_ids = {
            session.scalar(select(Location.id).where(Location.key == key))
            for key in item.get("location_keys", [])
        }
        desired_location_ids.discard(None)
        existing_links = {
            link.location_id: link
            for link in session.scalars(select(AccessBundleLocation).where(AccessBundleLocation.bundle_id == bundle.id)).all()
        }
        for location_id in desired_location_ids:
            if location_id not in existing_links:
                session.add(AccessBundleLocation(bundle_id=bundle.id, location_id=location_id))
                changed = True
        for location_id, link in existing_links.items():
            if location_id not in desired_location_ids:
                session.delete(link)
                changed = True
    if changed:
        session.flush()


def ensure_provider_host_map_seeded(session) -> None:
    ensure_locations_seeded(session)
    changed = False
    for item in get_settings().remnawave_host_map:
        location_id = session.scalar(select(Location.id).where(Location.key == item["location_key"]))
        if location_id is None:
            continue
        existing = session.scalar(
            select(ProviderHostMap).where(
                ProviderHostMap.provider_backend == item.get("provider_backend", "remnawave"),
                ProviderHostMap.location_id == location_id,
            )
        )
        if existing is None:
            session.add(
                ProviderHostMap(
                    location_id=location_id,
                    provider_backend=item.get("provider_backend", "remnawave"),
                    provider_host_id=item.get("provider_host_id") or item["location_key"],
                    host_key=item.get("host_key"),
                    config_profile_key=item.get("config_profile_key"),
                    visible=bool(item.get("visible", True)),
                    hidden=bool(item.get("hidden", False)),
                    remark=item.get("remark"),
                    host_tag=item.get("host_tag"),
                    payload={k: v for k, v in item.items() if k not in {"location_key", "provider_backend", "provider_host_id", "host_key", "config_profile_key", "visible", "hidden", "remark", "host_tag"}},
                )
            )
            changed = True
    if changed:
        session.flush()


def ensure_runtime_seeded(session) -> None:
    ensure_servers_seeded(session)
    ensure_plans_seeded(session)
    ensure_route_profiles_seeded(session)
    ensure_locations_seeded(session)
    ensure_access_bundles_seeded(session)
    ensure_provider_host_map_seeded(session)


def get_plan(session, duration_months: int) -> Plan:
    ensure_plans_seeded(session)
    plan = session.scalar(select(Plan).where(Plan.code == PLAN_CODE, Plan.duration_months == int(duration_months)))
    if plan is None:
        raise ValueError(f"Plan not found for duration={duration_months}")
    return plan


def get_access_bundle(session, code: str) -> AccessBundle:
    ensure_access_bundles_seeded(session)
    bundle = session.scalar(select(AccessBundle).where(AccessBundle.code == code))
    if bundle is None:
        raise ValueError(f"Bundle not found for code={code}")
    return bundle


def list_bundle_locations(session, bundle_code: str) -> list[Location]:
    ensure_access_bundles_seeded(session)
    stmt = (
        select(Location)
        .join(AccessBundleLocation, AccessBundleLocation.location_id == Location.id)
        .join(AccessBundle, AccessBundle.id == AccessBundleLocation.bundle_id)
        .where(AccessBundle.code == bundle_code, Location.is_active.is_(True))
        .order_by(Location.sort_order.asc(), Location.name.asc())
    )
    return list(session.scalars(stmt).all())


def list_catalog_locations(session) -> list[Location]:
    ensure_locations_seeded(session)
    return list(session.scalars(select(Location).where(Location.is_active.is_(True)).order_by(Location.sort_order.asc(), Location.name.asc())).all())


def ensure_provider_account(session, user_id: int, provider_backend: str, status: str = "pending") -> ProviderAccount:
    item = session.scalar(
        select(ProviderAccount).where(
            ProviderAccount.user_id == user_id,
            ProviderAccount.provider_backend == provider_backend,
        )
    )
    if item is None:
        item = ProviderAccount(user_id=user_id, provider_backend=provider_backend, status=status)
        session.add(item)
        session.flush()
    return item


def get_active_subscription(session, user_id: int) -> Subscription | None:
    return session.scalar(
        select(Subscription)
        .where(Subscription.user_id == user_id)
        .where(Subscription.status.notin_(["expired", "disabled", "deleted"]))
        .order_by(Subscription.ends_at_ts.desc(), Subscription.id.desc())
    )


def upsert_users_from_legacy(session, data: dict) -> None:
    for telegram_id_str, payload in data.items():
        user = ensure_user(
            session,
            int(telegram_id_str),
            username=payload.get("username"),
            first_name=payload.get("first_name"),
        )
        user.selected_server_key = payload.get("server_key")
        user.last_test_month = payload.get("last_test_month")


def users_to_legacy(session) -> dict:
    out = {}
    for user in session.scalars(select(User)).all():
        out[str(user.telegram_id)] = {
            "server_key": user.selected_server_key,
            "last_test_month": user.last_test_month,
        }
    return out


def upsert_keys_from_legacy(session, data: dict) -> None:
    existing = {item.key_uuid: item for item in session.scalars(select(VpnKey)).all()}
    incoming = set(data.keys())
    for key_uuid, payload in data.items():
        user = ensure_user(session, int(payload.get("user_id") or 0))
        item = existing.get(key_uuid)
        if item is None:
            item = VpnKey(key_uuid=key_uuid, user_id=user.id, server_key=payload.get("server_key") or "")
            session.add(item)
        item.user_id = user.id
        item.server_key = payload.get("server_key") or ""
        item.email = payload.get("email") or ""
        item.tier_id = payload.get("tier_id")
        item.is_active = bool(payload.get("is_active", True))
        item.is_test = bool(payload.get("is_test", False))
        item.created_at_ts = int(payload.get("created_at") or 0)
        item.expiry_timestamp = int(payload.get("expiry_timestamp") or 0)
        item.reminders_sent = list(payload.get("reminders_sent") or [])
        item.migrated_from = payload.get("migrated_from")
        item.migration_disable_at = payload.get("migration_disable_at")
        item.migrated_disabled_at = payload.get("migrated_disabled_at")
        item.expired_at = payload.get("expired_at")
        item.extra_data = {
            k: v
            for k, v in payload.items()
            if k not in {
                "user_id",
                "email",
                "is_active",
                "is_test",
                "server_key",
                "created_at",
                "expiry_timestamp",
                "tier_id",
                "reminders_sent",
                "migrated_from",
                "migration_disable_at",
                "migrated_disabled_at",
                "expired_at",
            }
        }
    for key_uuid, item in existing.items():
        if key_uuid not in incoming:
            session.delete(item)


def keys_to_legacy(session) -> dict:
    out = {}
    users = {u.id: u.telegram_id for u in session.scalars(select(User)).all()}
    for item in session.scalars(select(VpnKey)).all():
        payload = {
            "user_id": users.get(item.user_id, item.user_id),
            "email": item.email,
            "is_active": item.is_active,
            "is_test": item.is_test,
            "server_key": item.server_key,
            "created_at": item.created_at_ts,
            "expiry_timestamp": item.expiry_timestamp,
            "tier_id": item.tier_id,
            "reminders_sent": list(item.reminders_sent or []),
        }
        if item.migrated_from:
            payload["migrated_from"] = item.migrated_from
        if item.migration_disable_at is not None:
            payload["migration_disable_at"] = item.migration_disable_at
        if item.migrated_disabled_at is not None:
            payload["migrated_disabled_at"] = item.migrated_disabled_at
        if item.expired_at is not None:
            payload["expired_at"] = item.expired_at
        payload.update(item.extra_data or {})
        out[item.key_uuid] = payload
    return out


def upsert_referrals_from_legacy(session, data: dict) -> None:
    existing = {item.invited_telegram_id: item for item in session.scalars(select(Referral)).all()}
    incoming = set()
    for invited_id_str, payload in data.items():
        invited_id = int(invited_id_str)
        incoming.add(invited_id)
        item = existing.get(invited_id)
        if item is None:
            item = Referral(invited_telegram_id=invited_id, referrer_telegram_id=int(payload["referrer_id"]))
            session.add(item)
        item.referrer_telegram_id = int(payload["referrer_id"])
        item.has_purchased = bool(payload.get("has_purchased", False))
    for invited_id, item in existing.items():
        if invited_id not in incoming:
            session.delete(item)


def referrals_to_legacy(session) -> dict:
    out = {}
    for item in session.scalars(select(Referral)).all():
        out[str(item.invited_telegram_id)] = {
            "referrer_id": item.referrer_telegram_id,
            "has_purchased": item.has_purchased,
        }
    return out


def upsert_pending_payments_from_legacy(session, data: dict) -> None:
    existing = {item.id: item for item in session.scalars(select(Order).where(Order.status.like("pending%"))).all()}
    incoming = set()
    for request_id, payload in data.items():
        incoming.add(request_id)
        user = ensure_user(
            session,
            int(payload.get("user_id") or 0),
            username=payload.get("username"),
            first_name=payload.get("first_name"),
        )
        item = existing.get(request_id)
        if item is None:
            item = Order(
                id=request_id,
                user_id=user.id,
                amount_rub=int(payload.get("price_rub") or 0),
                status="pending_legacy",
                provider_backend="xui",
            )
            session.add(item)
        item.user_id = user.id
        item.chat_id = payload.get("chat_id")
        item.server_key = payload.get("server_key")
        item.key_uuid = payload.get("uuid")
        item.order_type = payload.get("type") or "subscription"
        item.duration_months = int(payload.get("duration_months") or 0)
        item.amount_rub = int(payload.get("price_rub") or 0)
        item.payment_provider = "legacy-manual"
        item.created_at_ts = int(payload.get("request_time") or 0)
        item.metadata_json = dict(payload)
    for request_id, item in existing.items():
        if request_id not in incoming:
            session.delete(item)


def pending_payments_to_legacy(session) -> dict:
    users = {u.id: u for u in session.scalars(select(User)).all()}
    out = {}
    for item in session.scalars(select(Order).where(Order.status.like("pending%"))).all():
        user = users.get(item.user_id)
        payload = dict(item.metadata_json or {})
        payload.update(
            {
                "user_id": user.telegram_id if user else item.user_id,
                "chat_id": item.chat_id,
                "username": user.username if user else None,
                "first_name": user.first_name if user else None,
                "server_key": item.server_key,
                "type": item.order_type,
                "uuid": item.key_uuid,
                "duration_months": item.duration_months,
                "price_rub": item.amount_rub,
                "request_time": item.created_at_ts,
            }
        )
        out[item.id] = payload
    return out


def add_ledger_entry(session, payload: dict) -> LedgerEntry:
    entry = LedgerEntry(
        ts=int(payload.get("ts") or time.time()),
        type=payload.get("type") or "unknown",
        request_id=payload.get("request_id"),
        user_telegram_id=payload.get("user_id"),
        username=payload.get("username"),
        tier_id=payload.get("tier_id"),
        duration_months=payload.get("duration_months"),
        server_key=payload.get("server_key"),
        amount_rub=int(payload.get("amount_rub") or 0),
        amount_kzt=int(payload.get("amount_kzt") or 0),
        amount_cny=int(payload.get("amount_cny") or 0),
        client_uuid=payload.get("client_uuid"),
        email=payload.get("email"),
        add_gb=payload.get("add_gb"),
        payload={
            k: v
            for k, v in payload.items()
            if k
            not in {
                "ts",
                "type",
                "request_id",
                "user_id",
                "username",
                "tier_id",
                "duration_months",
                "server_key",
                "amount_rub",
                "amount_kzt",
                "amount_cny",
                "client_uuid",
                "email",
                "add_gb",
            }
        },
    )
    session.add(entry)
    session.flush()
    return entry


def ledger_entries_to_legacy(session) -> list[dict]:
    out = []
    for item in session.scalars(select(LedgerEntry).order_by(LedgerEntry.ts.asc(), LedgerEntry.id.asc())).all():
        payload = {
            "ts": item.ts,
            "type": item.type,
            "request_id": item.request_id,
            "user_id": item.user_telegram_id,
            "username": item.username,
            "tier_id": item.tier_id,
            "duration_months": item.duration_months,
            "server_key": item.server_key,
            "amount_rub": item.amount_rub,
            "amount_kzt": item.amount_kzt,
            "amount_cny": item.amount_cny,
            "client_uuid": item.client_uuid,
            "email": item.email,
            "add_gb": item.add_gb,
        }
        payload.update(item.payload or {})
        out.append(payload)
    return out


def mark_webhook_processed(session, provider: str, event_type: str, object_id: str, dedupe_key: str, payload: dict) -> bool:
    exists = session.scalar(select(WebhookEvent).where(WebhookEvent.dedupe_key == dedupe_key))
    if exists:
        return False
    session.add(
        WebhookEvent(
            provider=provider,
            event_type=event_type,
            object_id=object_id,
            dedupe_key=dedupe_key,
            payload=payload,
        )
    )
    session.flush()
    return True
