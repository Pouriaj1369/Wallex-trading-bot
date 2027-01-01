import unittest

import auto_trader_v29 as research


class V29ExtendedHistoryTests(unittest.TestCase):
    def test_extended_history_thresholds(self):
        self.assertEqual(research.LOOKBACK_DAYS, 730)
        self.assertEqual(research.MIN_COVERAGE_DAYS, 700)
        self.assertEqual(research.MIN_CANDLES, 3700)
        self.assertEqual(research.TRAIN_FRACTION, 0.70)

    def test_research_scope_and_execution_locks(self):
        self.assertEqual(len(research.CANDIDATES), 43)
        self.assertGreaterEqual(research.MAX_MARKETS, 20)
        self.assertLessEqual(research.MAX_MARKETS, 25)
        self.assertEqual(research.MAX_SYMBOL_FETCH_SECONDS, 300)
        self.assertEqual(research.TIMEOUT, 10)
        self.assertEqual(research.HISTORY_CHUNK_BARS, 650)
        self.assertTrue(all(s["fee"] > 0 and s["slippage"] > 0 for s in research.COST_SCENARIOS))
        source = open("auto_trader_v29.py", encoding="utf-8").read()
        self.assertIn('"real_trading": False', source)
        self.assertIn('"paper_orders": False', source)
        self.assertIn('"withdrawals": False', source)
        self.assertIn('"risk_lock": True', source)
        portfolio = open("auto_trader_v29_portfolio.py", encoding="utf-8").read()
        self.assertIn('cache.get("source_report_version") != 29', portfolio)
        self.assertNotIn('cache.get("source_report_version") != 24', portfolio)

    def test_v29_engine_self_tests(self):
        research.run_self_tests()


if __name__ == "__main__":
    unittest.main()
