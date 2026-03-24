"""initial schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-03-24
"""

from alembic import op
import sqlalchemy as sa


revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("telegram_id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=255), nullable=True),
        sa.Column("first_name", sa.String(length=255), nullable=True),
        sa.Column("selected_server_key", sa.String(length=64), nullable=True),
        sa.Column("last_test_month", sa.String(length=16), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("telegram_id"),
    )
    op.create_index("ix_users_telegram_id", "users", ["telegram_id"])
    op.create_table(
        "servers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("panel_url", sa.String(length=512), nullable=False),
        sa.Column("base_path", sa.String(length=255), nullable=True),
        sa.Column("username", sa.String(length=255), nullable=True),
        sa.Column("password", sa.String(length=255), nullable=True),
        sa.Column("inbound_id", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("insecure_ssl", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("key"),
    )
    op.create_index("ix_servers_key", "servers", ["key"])
    op.create_table(
        "plans",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("duration_months", sa.Integer(), nullable=False),
        sa.Column("price_rub", sa.Integer(), nullable=False),
        sa.Column("data_limit_gb", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("code", "duration_months", name="uq_plan_code_duration"),
    )
    op.create_index("ix_plans_code", "plans", ["code"])
    op.create_index("ix_plans_duration_months", "plans", ["duration_months"])
    op.create_table(
        "referrals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("invited_telegram_id", sa.Integer(), nullable=False),
        sa.Column("referrer_telegram_id", sa.Integer(), nullable=False),
        sa.Column("has_purchased", sa.Boolean(), nullable=False),
        sa.Column("bonus_applied", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("invited_telegram_id"),
    )
    op.create_index("ix_referrals_invited_telegram_id", "referrals", ["invited_telegram_id"])
    op.create_index("ix_referrals_referrer_telegram_id", "referrals", ["referrer_telegram_id"])
    op.create_table(
        "vpn_keys",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key_uuid", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("server_key", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("tier_id", sa.String(length=64), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_test", sa.Boolean(), nullable=False),
        sa.Column("created_at_ts", sa.Integer(), nullable=False),
        sa.Column("expiry_timestamp", sa.Integer(), nullable=False),
        sa.Column("reminders_sent", sa.JSON(), nullable=False),
        sa.Column("migrated_from", sa.String(length=64), nullable=True),
        sa.Column("migration_disable_at", sa.Integer(), nullable=True),
        sa.Column("migrated_disabled_at", sa.Integer(), nullable=True),
        sa.Column("expired_at", sa.Integer(), nullable=True),
        sa.Column("extra_data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("key_uuid"),
    )
    op.create_index("ix_vpn_keys_key_uuid", "vpn_keys", ["key_uuid"])
    op.create_index("ix_vpn_keys_user_id", "vpn_keys", ["user_id"])
    op.create_index("ix_vpn_keys_server_key", "vpn_keys", ["server_key"])
    op.create_index("ix_vpn_keys_email", "vpn_keys", ["email"])
    op.create_table(
        "orders",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("chat_id", sa.Integer(), nullable=True),
        sa.Column("server_key", sa.String(length=64), nullable=True),
        sa.Column("key_uuid", sa.String(length=64), nullable=True),
        sa.Column("order_type", sa.String(length=32), nullable=False),
        sa.Column("duration_months", sa.Integer(), nullable=False),
        sa.Column("amount_rub", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("payment_provider", sa.String(length=32), nullable=True),
        sa.Column("payment_id", sa.String(length=128), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("payment_url", sa.Text(), nullable=True),
        sa.Column("provider_status", sa.String(length=64), nullable=True),
        sa.Column("provider_payload", sa.JSON(), nullable=False),
        sa.Column("created_at_ts", sa.Integer(), nullable=False),
        sa.Column("paid_at_ts", sa.Integer(), nullable=True),
        sa.Column("fulfilled_at_ts", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_orders_user_id", "orders", ["user_id"])
    op.create_index("ix_orders_order_type", "orders", ["order_type"])
    op.create_index("ix_orders_status", "orders", ["status"])
    op.create_index("ix_orders_payment_id", "orders", ["payment_id"])
    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.String(length=64), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("key_uuid", sa.String(length=64), nullable=False),
        sa.Column("duration_months", sa.Integer(), nullable=False),
        sa.Column("starts_at_ts", sa.Integer(), nullable=False),
        sa.Column("ends_at_ts", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_subscriptions_order_id", "subscriptions", ["order_id"])
    op.create_table(
        "ledger_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ts", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("user_telegram_id", sa.Integer(), nullable=True),
        sa.Column("username", sa.String(length=255), nullable=True),
        sa.Column("tier_id", sa.String(length=64), nullable=True),
        sa.Column("duration_months", sa.Integer(), nullable=True),
        sa.Column("server_key", sa.String(length=64), nullable=True),
        sa.Column("amount_rub", sa.Integer(), nullable=False),
        sa.Column("amount_kzt", sa.Integer(), nullable=False),
        sa.Column("amount_cny", sa.Integer(), nullable=False),
        sa.Column("client_uuid", sa.String(length=64), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("add_gb", sa.Integer(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_ledger_entries_ts", "ledger_entries", ["ts"])
    op.create_index("ix_ledger_entries_type", "ledger_entries", ["type"])
    op.create_index("ix_ledger_entries_user_telegram_id", "ledger_entries", ["user_telegram_id"])
    op.create_table(
        "webhook_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.String(length=128), nullable=False),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("dedupe_key"),
    )
    op.create_index("ix_webhook_events_provider", "webhook_events", ["provider"])
    op.create_index("ix_webhook_events_event_type", "webhook_events", ["event_type"])
    op.create_index("ix_webhook_events_object_id", "webhook_events", ["object_id"])
    op.create_index("ix_webhook_events_dedupe_key", "webhook_events", ["dedupe_key"])


def downgrade() -> None:
    op.drop_index("ix_webhook_events_dedupe_key", table_name="webhook_events")
    op.drop_index("ix_webhook_events_object_id", table_name="webhook_events")
    op.drop_index("ix_webhook_events_event_type", table_name="webhook_events")
    op.drop_index("ix_webhook_events_provider", table_name="webhook_events")
    op.drop_table("webhook_events")
    op.drop_index("ix_ledger_entries_user_telegram_id", table_name="ledger_entries")
    op.drop_index("ix_ledger_entries_type", table_name="ledger_entries")
    op.drop_index("ix_ledger_entries_ts", table_name="ledger_entries")
    op.drop_table("ledger_entries")
    op.drop_index("ix_subscriptions_order_id", table_name="subscriptions")
    op.drop_table("subscriptions")
    op.drop_index("ix_orders_payment_id", table_name="orders")
    op.drop_index("ix_orders_status", table_name="orders")
    op.drop_index("ix_orders_order_type", table_name="orders")
    op.drop_index("ix_orders_user_id", table_name="orders")
    op.drop_table("orders")
    op.drop_index("ix_vpn_keys_email", table_name="vpn_keys")
    op.drop_index("ix_vpn_keys_server_key", table_name="vpn_keys")
    op.drop_index("ix_vpn_keys_user_id", table_name="vpn_keys")
    op.drop_index("ix_vpn_keys_key_uuid", table_name="vpn_keys")
    op.drop_table("vpn_keys")
    op.drop_index("ix_referrals_referrer_telegram_id", table_name="referrals")
    op.drop_index("ix_referrals_invited_telegram_id", table_name="referrals")
    op.drop_table("referrals")
    op.drop_index("ix_plans_duration_months", table_name="plans")
    op.drop_index("ix_plans_code", table_name="plans")
    op.drop_table("plans")
    op.drop_index("ix_servers_key", table_name="servers")
    op.drop_table("servers")
    op.drop_index("ix_users_telegram_id", table_name="users")
    op.drop_table("users")

