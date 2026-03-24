from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    selected_server_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_test_month: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Server(Base):
    __tablename__ = "servers"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    panel_url: Mapped[str] = mapped_column(String(512))
    base_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    password: Mapped[str | None] = mapped_column(String(255), nullable=True)
    inbound_id: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    insecure_ssl: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(255))
    duration_months: Mapped[int] = mapped_column(Integer, index=True)
    price_rub: Mapped[int] = mapped_column(Integer)
    data_limit_gb: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    __table_args__ = (UniqueConstraint("code", "duration_months", name="uq_plan_code_duration"),)


class RouteProfile(Base):
    __tablename__ = "route_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    routing_mode: Mapped[str] = mapped_column(String(64), index=True)
    entry_country: Mapped[str | None] = mapped_column(String(16), nullable=True)
    egress_country: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_antiblock: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)


class Location(Base):
    __tablename__ = "locations"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    country_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    route_profile_code: Mapped[str] = mapped_column(String(64), index=True)
    provider_backend: Mapped[str] = mapped_column(String(32), default="remnawave", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_trial_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    is_antiblock: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=100)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)


class AccessBundle(Base):
    __tablename__ = "access_bundles"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_trial: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    device_limit: Mapped[int] = mapped_column(Integer, default=1)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)


class AccessBundleLocation(Base):
    __tablename__ = "access_bundle_locations"

    id: Mapped[int] = mapped_column(primary_key=True)
    bundle_id: Mapped[int] = mapped_column(ForeignKey("access_bundles.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("bundle_id", "location_id", name="uq_access_bundle_location"),)


class ProviderAccount(Base):
    __tablename__ = "provider_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    provider_backend: Mapped[str] = mapped_column(String(32), index=True)
    provider_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    provider_username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subscription_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    internal_squad: Mapped[str | None] = mapped_column(String(128), nullable=True)
    external_squad: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    last_synced_at_ts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user: Mapped["User"] = relationship("User")

    __table_args__ = (
        UniqueConstraint("user_id", "provider_backend", name="uq_provider_account_user_backend"),
        UniqueConstraint("provider_backend", "provider_user_id", name="uq_provider_account_backend_provider_user"),
    )


class ProviderHostMap(Base):
    __tablename__ = "provider_host_maps"

    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    provider_backend: Mapped[str] = mapped_column(String(32), index=True)
    provider_host_id: Mapped[str] = mapped_column(String(128), index=True)
    host_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    config_profile_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    visible: Mapped[bool] = mapped_column(Boolean, default=True)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)
    host_tag: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)

    location: Mapped["Location"] = relationship("Location")

    __table_args__ = (
        UniqueConstraint("provider_backend", "provider_host_id", name="uq_provider_host_backend_host"),
        UniqueConstraint("location_id", "provider_backend", name="uq_provider_host_location_backend"),
    )


class NodeInventory(Base):
    __tablename__ = "node_inventory"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_backend: Mapped[str] = mapped_column(String(32), index=True)
    node_key: Mapped[str] = mapped_column(String(128), index=True)
    country_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    panel_node_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="unknown")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)

    __table_args__ = (UniqueConstraint("provider_backend", "node_key", name="uq_node_inventory_backend_key"),)


class VpnKey(Base):
    __tablename__ = "vpn_keys"

    id: Mapped[int] = mapped_column(primary_key=True)
    key_uuid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    subscription_id: Mapped[int | None] = mapped_column(ForeignKey("subscriptions.id"), nullable=True, index=True)
    server_key: Mapped[str] = mapped_column(String(64), index=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    tier_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at_ts: Mapped[int] = mapped_column(Integer, default=0)
    expiry_timestamp: Mapped[int] = mapped_column(Integer, default=0)
    reminders_sent: Mapped[list] = mapped_column(JSON, default=list)
    migrated_from: Mapped[str | None] = mapped_column(String(64), nullable=True)
    migration_disable_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    migrated_disabled_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expired_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user: Mapped["User"] = relationship("User")


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    chat_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    server_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    key_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    order_type: Mapped[str] = mapped_column(String(32), index=True)
    duration_months: Mapped[int] = mapped_column(Integer)
    amount_rub: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), index=True)
    payment_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    payment_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payment_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider_backend: Mapped[str] = mapped_column(String(32), default="remnawave", index=True)
    access_bundle_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    device_limit: Mapped[int] = mapped_column(Integer, default=1)
    provider_payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at_ts: Mapped[int] = mapped_column(Integer, default=0)
    paid_at_ts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fulfilled_at_ts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user: Mapped["User"] = relationship("User")


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    provider_account_id: Mapped[int | None] = mapped_column(ForeignKey("provider_accounts.id"), nullable=True, index=True)
    key_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    duration_months: Mapped[int] = mapped_column(Integer)
    starts_at_ts: Mapped[int] = mapped_column(Integer)
    ends_at_ts: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), index=True)
    provider_backend: Mapped[str] = mapped_column(String(32), default="remnawave", index=True)
    access_bundle_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    device_limit: Mapped[int] = mapped_column(Integer, default=1)
    is_trial: Mapped[bool] = mapped_column(Boolean, default=False)
    connection_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user: Mapped["User"] = relationship("User")
    provider_account: Mapped["ProviderAccount | None"] = relationship("ProviderAccount")


class Referral(Base):
    __tablename__ = "referrals"

    id: Mapped[int] = mapped_column(primary_key=True)
    invited_telegram_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    referrer_telegram_id: Mapped[int] = mapped_column(Integer, index=True)
    has_purchased: Mapped[bool] = mapped_column(Boolean, default=False)
    bonus_applied: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[int] = mapped_column(Integer, index=True)
    type: Mapped[str] = mapped_column(String(32), index=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_telegram_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tier_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    server_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    amount_rub: Mapped[int] = mapped_column(Integer, default=0)
    amount_kzt: Mapped[int] = mapped_column(Integer, default=0)
    amount_cny: Mapped[int] = mapped_column(Integer, default=0)
    client_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    add_gb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WebhookEvent(Base):
    __tablename__ = "webhook_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    object_id: Mapped[str] = mapped_column(String(128), index=True)
    dedupe_key: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
