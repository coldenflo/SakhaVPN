import unittest

from app.catalog import PLAN_PRICES_RUB, get_plan_option


class CatalogTest(unittest.TestCase):
    def test_prices_match_product_decision(self):
        self.assertEqual(PLAN_PRICES_RUB, {1: 149, 3: 422, 6: 805, 12: 1519})

    def test_plan_option_returns_expected_price(self):
        self.assertEqual(get_plan_option(6).price_rub, 805)


if __name__ == "__main__":
    unittest.main()

