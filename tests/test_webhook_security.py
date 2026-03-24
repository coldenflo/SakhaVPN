import unittest

from app.integrations.yookassa import is_valid_notification_ip


class WebhookSecurityTest(unittest.TestCase):
    def test_known_yookassa_ip_is_allowed(self):
        self.assertTrue(is_valid_notification_ip("77.75.156.11"))

    def test_unknown_ip_is_rejected(self):
        self.assertFalse(is_valid_notification_ip("8.8.8.8"))


if __name__ == "__main__":
    unittest.main()

