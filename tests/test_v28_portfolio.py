import unittest
from unittest.mock import patch

import auto_trader_v28_portfolio as v28


def flat_candles(n=220):
    return [
        {"t": i * 14400, "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0}
        for i in range(n)
    ]


def signals_with(*indices, n=220):
    values = [False] * n
    for index in indices:
        values[index] = True
    return values


class V28PortfolioTests(unittest.TestCase):
    def test_exact_timestamp_alignment_and_common_panel(self):
        a = flat_candles()
        b = flat_candles()
        b = [bar for i, bar in enumerate(b) if not 20 <= i < 50]
        with self.assertRaisesRegex(ValueError, "common timestamp coverage"):
            v28.synchronize_markets([("AAA", a), ("BBB", b)])

    def test_duplicate_or_unsorted_timestamps_fail_closed(self):
        a = flat_candles()
        a[30]["t"] = a[29]["t"]
        with self.assertRaisesRegex(ValueError, "strictly increasing"):
            v28.synchronize_markets([("AAA", a)])

    def test_shared_cash_and_maximum_open_positions(self):
        markets = [(f"M{i}", flat_candles()) for i in range(6)]
        cfg = {
            "name": "SHARED_CASH_TEST", "kind": "ema", "fast": 8, "slow": 21,
            "rsi_low": 0, "rsi_high": 100, "trend": False,
            "stop_loss": 0.02, "take_profit": None, "max_hold_bars": 30,
        }
        with patch.object(v28.v24, "get_signal_series", return_value=signals_with(154)):
            result = v28.simulate_portfolio(markets, cfg)
        self.assertEqual(result["markets"], 6)
        self.assertEqual(result["accepted_entries"], v28.MAX_OPEN_POSITIONS)
        self.assertEqual(result["max_open_positions_seen"], v28.MAX_OPEN_POSITIONS)
        self.assertLessEqual(result["max_exposure_pct"], 80.0 + 1e-6)
        self.assertEqual(result["synchronized_bars"], 220)

    def test_atr_stop_is_used_instead_of_fixed_default(self):
        candles = flat_candles()
        candles[156].update({"l": 96.0, "c": 97.0})
        cfg = {
            "name": "ATR_STOP_TEST", "kind": "ema", "fast": 8, "slow": 21,
            "rsi_low": 0, "rsi_high": 100, "trend": False,
            "atr_stop_multiple": 1.0, "atr_target_multiple": 10.0,
            "max_hold_bars": 20,
        }
        with patch.object(v28.v24, "get_signal_series", return_value=signals_with(154)):
            result = v28.simulate_portfolio([("AAA", candles)], cfg, fee=0, slippage=0)
        self.assertEqual(result["trades"], 1)
        self.assertEqual(result["accepted_entries"], 1)
        self.assertEqual(result["max_open_positions_seen"], 1)

    def test_entry_bar_stop_is_applied_immediately_and_before_target(self):
        candles = flat_candles()
        # Signal at 154 enters at the next candle's open (index 155).
        # Both stop and target are touched; conservative stop-first must win.
        candles[155].update({"h": 106.0, "l": 97.0, "c": 102.0})
        cfg = {
            "name": "ENTRY_BAR_STOP_FIRST", "kind": "ema", "fast": 8, "slow": 21,
            "rsi_low": 0, "rsi_high": 100, "trend": False,
            "stop_loss": 0.02, "take_profit": 0.04, "max_hold_bars": 20,
        }
        with patch.object(v28.v24, "get_signal_series", return_value=signals_with(154)):
            result = v28.simulate_portfolio([("AAA", candles)], cfg, fee=0, slippage=0)
        self.assertEqual(result["trades"], 1)
        self.assertEqual(result["accepted_entries"], 1)
        self.assertLess(result["net_pnl"], 0.0)

    def test_entry_bar_target_is_applied_without_waiting_for_next_bar(self):
        candles = flat_candles()
        candles[155].update({"h": 105.0, "l": 99.0, "c": 103.0})
        cfg = {
            "name": "ENTRY_BAR_TARGET", "kind": "ema", "fast": 8, "slow": 21,
            "rsi_low": 0, "rsi_high": 100, "trend": False,
            "stop_loss": 0.02, "take_profit": 0.04, "max_hold_bars": 20,
        }
        with patch.object(v28.v24, "get_signal_series", return_value=signals_with(154)):
            result = v28.simulate_portfolio([("AAA", candles)], cfg, fee=0, slippage=0)
        self.assertEqual(result["trades"], 1)
        self.assertEqual(result["accepted_entries"], 1)
        self.assertGreater(result["net_pnl"], 0.0)

    def test_trailing_stop_uses_previous_completed_high(self):
        candles = flat_candles()
        candles[156].update({"h": 104.0, "l": 102.0, "c": 103.0})
        candles[157].update({"o": 103.0, "h": 105.0, "l": 100.5, "c": 102.0})
        cfg = {
            "name": "TRAIL_TEST", "kind": "ema", "fast": 8, "slow": 21,
            "rsi_low": 0, "rsi_high": 100, "trend": False,
            "stop_loss": 0.05, "take_profit": None,
            "trailing_activation": 0.02, "trailing_distance": 0.025,
            "max_hold_bars": 20,
        }
        with patch.object(v28.v24, "get_signal_series", return_value=signals_with(154)):
            result = v28.simulate_portfolio([("AAA", candles)], cfg, fee=0, slippage=0)
        self.assertEqual(result["trades"], 1)
        self.assertEqual(result["max_open_positions_seen"], 1)


    def test_market_and_exit_diagnostics_include_trade_counts_and_average_pnl(self):
        candles = flat_candles()
        candles[155].update({"h": 106.0, "l": 97.0, "c": 102.0})
        cfg = {
            "name": "ATTRIBUTION_TEST", "kind": "ema", "fast": 8, "slow": 21,
            "rsi_low": 0, "rsi_high": 100, "trend": False,
            "stop_loss": 0.02, "take_profit": 0.04, "max_hold_bars": 20,
        }
        with patch.object(v28.v24, "get_signal_series", return_value=signals_with(154)):
            result = v28.simulate_portfolio([("AAA", candles)], cfg, fee=0, slippage=0)
        self.assertEqual(result["market_pnl_all"][0]["symbol"], "AAA")
        self.assertEqual(result["market_pnl_all"][0]["trades"], 1)
        self.assertEqual(result["exit_reason_breakdown"]["STOP"]["trades"], 1)
        self.assertLess(result["exit_reason_breakdown"]["STOP"]["average_pnl"], 0.0)
        self.assertEqual(result["worst_five_loss_concentration_pct"], 100.0)

    def test_research_candidates_add_pre_registered_exit_and_filter_variants(self):
        original_names = {cfg["name"] for cfg in v28.v24.CANDIDATES}
        candidates = v28._build_research_candidates()
        names = {cfg["name"] for cfg in candidates}
        self.assertEqual(len(candidates), len(names))
        self.assertTrue(original_names.issubset(names))
        self.assertEqual(len(candidates) - len(original_names), 8)
        tp_variant = next(x for x in candidates if x["name"].endswith("_TP100"))
        self.assertEqual(tp_variant["take_profit"], 0.10)
        adx_variant = next(x for x in candidates if x["name"].endswith("_ADX30"))
        self.assertEqual(adx_variant["adx_min"], 30)
        atr_variant = next(x for x in candidates if x["name"].endswith("_ATR18_TARGET45"))
        self.assertEqual(atr_variant["atr_stop_multiple"], 1.8)
        self.assertEqual(atr_variant["atr_target_multiple"], 4.5)
        # Variants must not mutate the source candidate definitions.
        self.assertNotIn("atr_stop_multiple", next(x for x in v28.v24.CANDIDATES if x["name"] == "DONCHIAN_DI_ATR_CAP_CLOSE65"))

    def test_empty_input_is_safe_error(self):
        with self.assertRaisesRegex(ValueError, "No markets"):
            v28.simulate_portfolio([], {})

    def test_train_fraction_controls_chronological_oos_start(self):
        candles = flat_candles()
        cfg = {
            "name": "FOLD_BOUNDARY_TEST", "kind": "ema", "fast": 8, "slow": 21,
            "rsi_low": 0, "rsi_high": 100, "trend": False,
            "stop_loss": 0.02, "take_profit": None, "max_hold_bars": 10,
        }
        with patch.object(v28.v24, "get_signal_series", return_value=signals_with(154)):
            early = v28.simulate_portfolio([("AAA", candles)], cfg, fee=0, slippage=0, train_fraction=0.50)
            late = v28.simulate_portfolio([("AAA", candles)], cfg, fee=0, slippage=0, train_fraction=0.80)
        self.assertEqual(early["accepted_entries"], 1)
        self.assertEqual(late["accepted_entries"], 0)

    def test_invalid_train_fraction_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "train_fraction"):
            v28.simulate_portfolio([("AAA", flat_candles())], {}, train_fraction=1.0)

    def test_ranking_prefers_observed_trades_over_zero_trade_flat_return(self):
        no_trade = {
            "qualified": False,
            "has_trades_in_every_fold_and_cost": False,
            "minimum_trades_per_fold_and_cost": 0,
            "total_trades_all_folds_and_costs": 0,
            "worst_stress_return_pct": 0.0,
            "worst_stress_profit_factor": 0.0,
            "worst_return_all_folds_and_costs_pct": 0.0,
            "worst_profit_factor_all_folds_and_costs": 0.0,
        }
        losing_but_observed = {
            "qualified": False,
            "has_trades_in_every_fold_and_cost": True,
            "minimum_trades_per_fold_and_cost": 3,
            "total_trades_all_folds_and_costs": 90,
            "worst_stress_return_pct": -8.0,
            "worst_stress_profit_factor": 0.4,
            "worst_return_all_folds_and_costs_pct": -8.0,
            "worst_profit_factor_all_folds_and_costs": 0.4,
        }
        self.assertGreater(
            v28._candidate_ranking_key(losing_but_observed),
            v28._candidate_ranking_key(no_trade),
        )

    def test_ranking_prefers_robust_return_before_larger_trade_count(self):
        larger_losing_sample = {
            "qualified": False,
            "has_trades_in_every_fold_and_cost": True,
            "minimum_trades_per_fold_and_cost": 20,
            "worst_return_all_folds_and_costs_pct": -12.0,
            "worst_profit_factor_all_folds_and_costs": 0.3,
            "worst_stress_return_pct": -12.0,
        }
        smaller_but_less_bad_sample = {
            "qualified": False,
            "has_trades_in_every_fold_and_cost": True,
            "minimum_trades_per_fold_and_cost": 5,
            "worst_return_all_folds_and_costs_pct": -2.0,
            "worst_profit_factor_all_folds_and_costs": 0.8,
            "worst_stress_return_pct": -2.0,
        }
        self.assertGreater(
            v28._candidate_ranking_key(smaller_but_less_bad_sample),
            v28._candidate_ranking_key(larger_losing_sample),
        )


if __name__ == "__main__":
    unittest.main()
