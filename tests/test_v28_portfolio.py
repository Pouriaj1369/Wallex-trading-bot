import unittest
from unittest.mock import patch
import auto_trader_v28_portfolio as v28


def candles(count=100, base=100.0):
    return [{"t": i * 4 * 3600, "o": base, "h": base * 1.01,
             "l": base * 0.99, "c": base} for i in range(count)]


class V28PortfolioTests(unittest.TestCase):
    def test_allocator_respects_cash_and_exposure_with_pro_rata_sizing(self):
        result = v28.allocate_entry_notionals(
            {"AAA": 40000, "BBB": 40000, "CCC": 40000},
            available_cash=50000, remaining_exposure=30000, slots=3
        )
        self.assertEqual(set(result), {"AAA", "BBB", "CCC"})
        self.assertAlmostEqual(sum(result.values()), 30000)
        self.assertAlmostEqual(result["AAA"], 10000)
        self.assertTrue(all(value >= 0 for value in result.values()))

    def test_allocator_respects_position_slots(self):
        result = v28.allocate_entry_notionals(
            {"AAA": 10000, "BBB": 10000, "CCC": 10000},
            available_cash=50000, remaining_exposure=50000, slots=2
        )
        self.assertEqual(len(result), 2)
        self.assertLessEqual(sum(result.values()), 50000)

    def test_shared_cash_portfolio_executes_simultaneous_signals_without_negative_cash(self):
        data = {"AAA": candles(), "BBB": candles(base=200.0)}
        signals = [False] * 100
        signals[70] = True
        cfg = {"name": "TEST", "kind": "test", "stop_loss": 0.10,
               "take_profit": 0.20, "max_hold_bars": 10}
        with patch.object(v28.v24, "get_signal_series", return_value=signals):
            result = v28.run_shared_cash_portfolio(data, cfg, 0.003, 0.002)
        self.assertEqual(result["markets"], 2)
        self.assertEqual(result["trades"], 2)
        self.assertLessEqual(result["max_open_positions"], v28.MAX_OPEN_POSITIONS)
        self.assertLessEqual(result["peak_gross_exposure_pct"], 80.0 + 1e-6)
        self.assertGreater(result["ending_equity"], 0)
        self.assertIn("buy_hold_equal_weight_return_pct", result)
        self.assertIn("excess_vs_buy_hold_pct", result)
        self.assertEqual(set(result["market_trade_summary"]), {"AAA", "BBB"})
        self.assertEqual(result["market_trade_summary"]["AAA"]["trades"], 1)


    def test_zero_trade_candidates_are_not_ranked_as_leaders(self):
        def row(trades, base, moderate, stress, pf):
            return {
                "BASE": {"trades": trades, "return_pct": base, "profit_factor": pf},
                "MODERATE": {"trades": trades, "return_pct": moderate, "profit_factor": pf},
                "STRESS": {"trades": trades, "return_pct": stress, "profit_factor": pf},
            }
        ranked, zero = v28.rank_candidate_results({
            "NO_TRADES": row(0, 0.0, 0.0, 0.0, None),
            "LOSING_ACTIVE": row(45, -2.0, -4.0, -6.0, 0.7),
            "LESS_BAD_ACTIVE": row(35, -1.0, -2.0, -3.0, 0.9),
        })
        self.assertEqual([x["name"] for x in ranked], ["LESS_BAD_ACTIVE", "LOSING_ACTIVE"])
        self.assertEqual(zero, ["NO_TRADES"])
        self.assertTrue(all(x["base"]["trades"] > 0 for x in ranked))

    def test_no_signal_returns_no_trades(self):
        with patch.object(v28.v24, "get_signal_series", return_value=[False] * 100):
            result = v28.run_shared_cash_portfolio(
                {"AAA": candles()}, {"name": "NONE", "kind": "test"}, 0.003, 0.002
            )
        self.assertEqual(result["trades"], 0)
        self.assertEqual(result["return_pct"], 0.0)


if __name__ == "__main__":
    unittest.main()
