import unittest
from unittest.mock import patch
import auto_trader_v28_portfolio as v28

class V28PortfolioTests(unittest.TestCase):
    def test_shared_cash_caps_positions_and_reports_metrics(self):
        candles = []
        for i in range(220):
            candles.append({"t": i * 14400, "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0})
        signals = [False] * 220
        signals[153] = True
        cfg = {"stop_loss": 0.02, "take_profit": 0.04, "max_hold_bars": 4}
        with patch.object(v28.v24, "get_signal_series", return_value=signals):
            result = v28.simulate_portfolio([("AAA", candles), ("BBB", candles)], cfg)
        self.assertEqual(result["markets"], 2)
        self.assertGreaterEqual(result["trades"], 1)
        self.assertIn("max_drawdown_pct", result)

    def test_empty_market_input_is_safe(self):
        result = v28.simulate_portfolio([], {})
        self.assertEqual(result["trades"], 0)
        self.assertEqual(result["ending_equity"], v28.START_CASH)

if __name__ == "__main__":
    unittest.main()
