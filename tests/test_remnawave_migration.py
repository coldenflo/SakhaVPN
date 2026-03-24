import os
import unittest

TEST_DB_PATH = "./test_remnawave_migration.db"
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)
os.environ.setdefault("AUTO_CREATE_SCHEMA", "1")
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH}"

from app.db import init_db, session_scope
from app.repositories import ensure_runtime_seeded, get_access_bundle, list_catalog_locations
from app.services.orders import create_order
from app.services.subscriptions import get_catalog_locations_state
from app.settings import get_settings


class RemnawaveMigrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        with session_scope() as session:
            ensure_runtime_seeded(session)

    def test_default_provider_backend_is_remnawave(self):
        self.assertEqual(get_settings().provider_backend, "remnawave")

    def test_catalog_contains_antiblock_locations(self):
        locations = get_catalog_locations_state()
        self.assertTrue(any(item["anti_block"] for item in locations))
        self.assertTrue(any(item["key"] == "finland" for item in locations))

    def test_runtime_seed_contains_paid_bundle(self):
        with session_scope() as session:
            bundle = get_access_bundle(session, get_settings().paid_bundle_code)
            bundle_device_limit = bundle.device_limit
            location_keys = [item.key for item in list_catalog_locations(session)]
        self.assertEqual(bundle_device_limit, get_settings().paid_device_limit)
        self.assertIn("antiblock-germany", location_keys)

    def test_order_defaults_to_subscription_bundle(self):
        order = create_order(
            user_id=999001,
            username="tester",
            first_name="Test",
            chat_id=999001,
            server_key=None,
            duration_months=1,
            order_type="purchase",
            key_uuid=None,
            source="test",
        )
        self.assertEqual(order.provider_backend, get_settings().provider_backend)
        self.assertEqual(order.access_bundle_code, get_settings().paid_bundle_code)
        self.assertEqual(order.device_limit, get_settings().paid_device_limit)


if __name__ == "__main__":
    unittest.main()
