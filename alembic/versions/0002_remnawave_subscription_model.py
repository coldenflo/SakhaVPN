"""remnawave subscription model

Revision ID: 0002_remnawave_subscription_model
Revises: 0001_initial
Create Date: 2026-03-24
"""

from alembic import op
import sqlalchemy as sa


revision = "0002_remnawave_subscription_model"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "route_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("routing_mode", sa.String(length=64), nullable=False),
        sa.Column("entry_country", sa.String(length=16), nullable=True),
        sa.Column("egress_country", sa.String(length=16), nullable=True),
        sa.Column("is_antiblock", sa.Boolean(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("code"),
    )
    op.create_index("ix_route_profiles_code", "route_profiles", ["code"])
    op.create_index("ix_route_profiles_routing_mode", "route_profiles", ["routing_mode"])

    op.create_table(
        "locations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("country_code", sa.String(length=16), nullable=True),
        sa.Column("route_profile_code", sa.String(length=64), nullable=False),
        sa.Column("provider_backend", sa.String(length=32), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_trial_enabled", sa.Boolean(), nullable=False),
        sa.Column("is_antiblock", sa.Boolean(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("key"),
    )
    op.create_index("ix_locations_key", "locations", ["key"])

    op.create_table(
        "access_bundles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_trial", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("device_limit", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("code"),
    )
    op.create_index("ix_access_bundles_code", "access_bundles", ["code"])

    op.create_table(
        "access_bundle_locations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("bundle_id", sa.Integer(), sa.ForeignKey("access_bundles.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("locations.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("bundle_id", "location_id", name="uq_access_bundle_location"),
    )
    op.create_index("ix_access_bundle_locations_bundle_id", "access_bundle_locations", ["bundle_id"])
    op.create_index("ix_access_bundle_locations_location_id", "access_bundle_locations", ["location_id"])

    op.create_table(
        "provider_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("provider_backend", sa.String(length=32), nullable=False),
        sa.Column("provider_user_id", sa.String(length=128), nullable=True),
        sa.Column("provider_username", sa.String(length=255), nullable=True),
        sa.Column("subscription_url", sa.Text(), nullable=True),
        sa.Column("internal_squad", sa.String(length=128), nullable=True),
        sa.Column("external_squad", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("last_synced_at_ts", sa.Integer(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", "provider_backend", name="uq_provider_account_user_backend"),
        sa.UniqueConstraint("provider_backend", "provider_user_id", name="uq_provider_account_backend_provider_user"),
    )
    op.create_index("ix_provider_accounts_user_id", "provider_accounts", ["user_id"])
    op.create_index("ix_provider_accounts_provider_backend", "provider_accounts", ["provider_backend"])
    op.create_index("ix_provider_accounts_provider_user_id", "provider_accounts", ["provider_user_id"])
    op.create_index("ix_provider_accounts_status", "provider_accounts", ["status"])

    op.create_table(
        "provider_host_maps",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("locations.id"), nullable=False),
        sa.Column("provider_backend", sa.String(length=32), nullable=False),
        sa.Column("provider_host_id", sa.String(length=128), nullable=False),
        sa.Column("host_key", sa.String(length=128), nullable=True),
        sa.Column("config_profile_key", sa.String(length=128), nullable=True),
        sa.Column("visible", sa.Boolean(), nullable=False),
        sa.Column("hidden", sa.Boolean(), nullable=False),
        sa.Column("remark", sa.String(length=255), nullable=True),
        sa.Column("host_tag", sa.String(length=128), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("provider_backend", "provider_host_id", name="uq_provider_host_backend_host"),
        sa.UniqueConstraint("location_id", "provider_backend", name="uq_provider_host_location_backend"),
    )
    op.create_index("ix_provider_host_maps_location_id", "provider_host_maps", ["location_id"])
    op.create_index("ix_provider_host_maps_provider_backend", "provider_host_maps", ["provider_backend"])
    op.create_index("ix_provider_host_maps_provider_host_id", "provider_host_maps", ["provider_host_id"])

    op.create_table(
        "node_inventory",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider_backend", sa.String(length=32), nullable=False),
        sa.Column("node_key", sa.String(length=128), nullable=False),
        sa.Column("country_code", sa.String(length=16), nullable=True),
        sa.Column("role", sa.String(length=32), nullable=True),
        sa.Column("panel_node_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("provider_backend", "node_key", name="uq_node_inventory_backend_key"),
    )
    op.create_index("ix_node_inventory_provider_backend", "node_inventory", ["provider_backend"])
    op.create_index("ix_node_inventory_node_key", "node_inventory", ["node_key"])

    with op.batch_alter_table("vpn_keys") as batch_op:
        batch_op.add_column(sa.Column("subscription_id", sa.Integer(), nullable=True))
        batch_op.create_index("ix_vpn_keys_subscription_id", ["subscription_id"])
        batch_op.create_foreign_key("fk_vpn_keys_subscription_id", "subscriptions", ["subscription_id"], ["id"])

    with op.batch_alter_table("orders") as batch_op:
        batch_op.add_column(sa.Column("provider_backend", sa.String(length=32), nullable=False, server_default="remnawave"))
        batch_op.add_column(sa.Column("access_bundle_code", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("device_limit", sa.Integer(), nullable=False, server_default="1"))
        batch_op.create_index("ix_orders_provider_backend", ["provider_backend"])

    with op.batch_alter_table("subscriptions") as batch_op:
        batch_op.add_column(sa.Column("user_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("provider_account_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("provider_backend", sa.String(length=32), nullable=False, server_default="remnawave"))
        batch_op.add_column(sa.Column("access_bundle_code", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("device_limit", sa.Integer(), nullable=False, server_default="1"))
        batch_op.add_column(sa.Column("is_trial", sa.Boolean(), nullable=False, server_default=sa.text("0")))
        batch_op.add_column(sa.Column("connection_url", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"))
        batch_op.add_column(sa.Column("updated_at", sa.DateTime(), nullable=True))
        batch_op.create_index("ix_subscriptions_user_id", ["user_id"])
        batch_op.create_index("ix_subscriptions_provider_account_id", ["provider_account_id"])
        batch_op.create_index("ix_subscriptions_provider_backend", ["provider_backend"])
        batch_op.create_index("ix_subscriptions_access_bundle_code", ["access_bundle_code"])
        batch_op.create_foreign_key("fk_subscriptions_user_id", "users", ["user_id"], ["id"])
        batch_op.create_foreign_key("fk_subscriptions_provider_account_id", "provider_accounts", ["provider_account_id"], ["id"])

    op.execute("UPDATE orders SET provider_backend='xui' WHERE provider_backend IS NULL")
    op.execute("UPDATE orders SET device_limit=1 WHERE device_limit IS NULL")
    op.execute("UPDATE subscriptions SET user_id = (SELECT user_id FROM orders WHERE orders.id = subscriptions.order_id) WHERE user_id IS NULL")
    op.execute("UPDATE subscriptions SET provider_backend='xui' WHERE provider_backend IS NULL")
    op.execute("UPDATE subscriptions SET is_trial=0 WHERE is_trial IS NULL")
    op.execute("UPDATE subscriptions SET metadata_json='{}' WHERE metadata_json IS NULL")
    op.execute("UPDATE subscriptions SET updated_at = created_at WHERE updated_at IS NULL")

    with op.batch_alter_table("orders") as batch_op:
        batch_op.alter_column("provider_backend", server_default=None)
        batch_op.alter_column("device_limit", server_default=None)

    with op.batch_alter_table("subscriptions") as batch_op:
        batch_op.alter_column("user_id", nullable=False)
        batch_op.alter_column("provider_backend", server_default=None)
        batch_op.alter_column("device_limit", server_default=None)
        batch_op.alter_column("is_trial", server_default=None)
        batch_op.alter_column("metadata_json", server_default=None)
        batch_op.alter_column("updated_at", nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("subscriptions") as batch_op:
        batch_op.drop_constraint("fk_subscriptions_provider_account_id", type_="foreignkey")
        batch_op.drop_constraint("fk_subscriptions_user_id", type_="foreignkey")
        batch_op.drop_index("ix_subscriptions_access_bundle_code")
        batch_op.drop_index("ix_subscriptions_provider_backend")
        batch_op.drop_index("ix_subscriptions_provider_account_id")
        batch_op.drop_index("ix_subscriptions_user_id")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("metadata_json")
        batch_op.drop_column("connection_url")
        batch_op.drop_column("is_trial")
        batch_op.drop_column("device_limit")
        batch_op.drop_column("access_bundle_code")
        batch_op.drop_column("provider_backend")
        batch_op.drop_column("provider_account_id")
        batch_op.drop_column("user_id")

    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_index("ix_orders_provider_backend")
        batch_op.drop_column("device_limit")
        batch_op.drop_column("access_bundle_code")
        batch_op.drop_column("provider_backend")

    with op.batch_alter_table("vpn_keys") as batch_op:
        batch_op.drop_constraint("fk_vpn_keys_subscription_id", type_="foreignkey")
        batch_op.drop_index("ix_vpn_keys_subscription_id")
        batch_op.drop_column("subscription_id")

    op.drop_index("ix_node_inventory_node_key", table_name="node_inventory")
    op.drop_index("ix_node_inventory_provider_backend", table_name="node_inventory")
    op.drop_table("node_inventory")

    op.drop_index("ix_provider_host_maps_provider_host_id", table_name="provider_host_maps")
    op.drop_index("ix_provider_host_maps_provider_backend", table_name="provider_host_maps")
    op.drop_index("ix_provider_host_maps_location_id", table_name="provider_host_maps")
    op.drop_table("provider_host_maps")

    op.drop_index("ix_provider_accounts_status", table_name="provider_accounts")
    op.drop_index("ix_provider_accounts_provider_user_id", table_name="provider_accounts")
    op.drop_index("ix_provider_accounts_provider_backend", table_name="provider_accounts")
    op.drop_index("ix_provider_accounts_user_id", table_name="provider_accounts")
    op.drop_table("provider_accounts")

    op.drop_index("ix_access_bundle_locations_location_id", table_name="access_bundle_locations")
    op.drop_index("ix_access_bundle_locations_bundle_id", table_name="access_bundle_locations")
    op.drop_table("access_bundle_locations")

    op.drop_index("ix_access_bundles_code", table_name="access_bundles")
    op.drop_table("access_bundles")

    op.drop_index("ix_locations_key", table_name="locations")
    op.drop_table("locations")

    op.drop_index("ix_route_profiles_routing_mode", table_name="route_profiles")
    op.drop_index("ix_route_profiles_code", table_name="route_profiles")
    op.drop_table("route_profiles")
