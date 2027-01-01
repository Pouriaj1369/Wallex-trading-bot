import unittest

from auto_trader_v9 import pooled_profit_factor


class PooledProfitFactorTests(unittest.TestCase):
    def test_pools_gains_and_losses_instead_of_averaging_ratios(self):
        rows = [
            {"gross_profit_pct": 10.0, "gross_loss_pct": 5.0},
            {"gross_profit_pct": 2.0, "gross_loss_pct": 8.0},
        ]
        self.assertEqual(pooled_profit_factor(rows), 0.923)

    def test_no_losses_with_gains_returns_sentinel(self):
        self.assertEqual(pooled_profit_factor([{"gross_profit_pct": 2.0, "gross_loss_pct": 0.0}]), 99.0)

    def test_no_trades_returns_zero(self):
        self.assertEqual(pooled_profit_factor([]), 0.0)

    def test_zero_profit_and_zero_loss_returns_zero(self):
        self.assertEqual(pooled_profit_factor([{"gross_profit_pct": 0.0, "gross_loss_pct": 0.0}]), 0.0)


if __name__ == "__main__":
    unittest.main()
