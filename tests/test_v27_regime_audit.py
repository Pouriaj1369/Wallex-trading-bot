import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import auto_trader_v27_regime_audit as v27


def sample():
    return {
        "version": 24, "generated_utc": "2026-01-01T00:00:00Z",
        "entries_enabled": False, "paper_orders": False, "real_trading": False, "withdrawals": False,
        "markets_selected": 25, "valid_markets": 24, "history_quality": {"AAA": {"candles": 2000, "coverage_days": 360, "bar_density_pct": 98.0, "max_gap_hours": 4}},
        "rejected_markets": {"BADTMN": "OK; candles=1756; hourly=7030; incomplete_4h_buckets=2", "OLDTMN": "INSUFFICIENT_HISTORY: candles<1900"},
        "candidate_parameters": [{"name": "T", "kind": "trend"}],
        "base_cost_summaries": {"T": {"regime_windows": {
            "BULL": {"windows": 10, "total_trades": 40, "average_strategy_return_pct": 1.0, "average_buy_hold_pct": 0.5},
            "BEAR": {"windows": 10, "total_trades": 40, "average_strategy_return_pct": -1.0, "average_buy_hold_pct": -0.5},
            "SIDEWAYS": {"windows": 10, "total_trades": 40, "average_strategy_return_pct": 0.2, "average_buy_hold_pct": 0.1}}}},
        "base_cost_trade_diagnostics": {"T": {"entry_regime_diagnostics_lookback_30d": {
            "BULL": {"trades": 40, "profit_factor": 1.2, "net_pnl_tmn": 10},
            "BEAR": {"trades": 40, "profit_factor": 0.8, "net_pnl_tmn": -10},
            "SIDEWAYS": {"trades": 40, "profit_factor": 1.0, "net_pnl_tmn": 0}}}},
        "cost_sensitivity": {"STRESS": {"T": {"pooled_profit_factor": 0.9, "average_oos_market_return_pct": -0.2}}},
        "walk_forward_fold_robustness": {"candidates": {"T": {"folds": [
            {"average_oos_market_return_pct": 1, "pooled_profit_factor": 1.2},
            {"average_oos_market_return_pct": 1, "pooled_profit_factor": 1.2},
            {"average_oos_market_return_pct": 1, "pooled_profit_factor": 1.2}]}}},
        "qualification": {"T": False}
    }


class V27Tests(unittest.TestCase):
    def test_report_is_research_only_and_detects_supported_regime(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp)/"source.json", Path(tmp)/"out.json"
            src.write_text(json.dumps(sample()), encoding="utf-8")
            with patch.object(v27, "SOURCE", src), patch.object(v27, "OUTPUT", out):
                v27.main()
            result = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "BLOCKED")
            self.assertEqual(result["candidates"][0]["supported_regimes_for_further_validation_only"], ["BULL"])
            self.assertFalse(result["execution"]["real_trading"])
            self.assertFalse(result["execution"]["paper_orders"])
            self.assertTrue(result["execution"]["risk_lock"])
            self.assertEqual(result["data_quality"]["excluded_markets"], 1)
            self.assertEqual(result["data_quality"]["excluded_market_details"]["BADTMN"], "OK; candles=1756; hourly=7030; incomplete_4h_buckets=2")
            self.assertEqual(result["data_quality"]["rejection_reason_counts"]["INSUFFICIENT_CANDLES"], 1)
            self.assertEqual(result["data_quality"]["rejection_reason_counts"]["INSUFFICIENT_HISTORY"], 1)
            self.assertTrue(any("BADTMN excluded [INSUFFICIENT_CANDLES]" in warning for warning in result["data_quality_warnings"]))

    def test_nonlocked_source_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp)/"source.json", Path(tmp)/"out.json"
            data = sample()
            data["real_trading"] = True
            src.write_text(json.dumps(data), encoding="utf-8")
            with patch.object(v27, "SOURCE", src), patch.object(v27, "OUTPUT", out):
                with self.assertRaises(SystemExit):
                    v27.main()

    def test_wrong_version_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp)/"source.json", Path(tmp)/"out.json"
            data = sample()
            data["version"] = 25
            src.write_text(json.dumps(data), encoding="utf-8")
            with patch.object(v27, "SOURCE", src), patch.object(v27, "OUTPUT", out):
                with self.assertRaises(SystemExit):
                    v27.main()


if __name__ == "__main__":
    unittest.main()
