import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import auto_trader_v26_diagnostics as v26


def sample_report():
    folds = [
        {"train_fraction": 0.5, "markets_tested": 25, "oos_trades": 50,
         "pooled_profit_factor": 1.3, "oos_win_rate_pct": 55,
         "average_oos_market_return_pct": 2.0,
         "excess_vs_fixed_exposure_buy_hold_pct": 1.0,
         "profitable_markets": 12, "average_oos_max_drawdown_pct": 4.0},
        {"train_fraction": 0.6, "markets_tested": 25, "oos_trades": 45,
         "pooled_profit_factor": 1.25, "oos_win_rate_pct": 53,
         "average_oos_market_return_pct": 1.5,
         "excess_vs_fixed_exposure_buy_hold_pct": 0.5,
         "profitable_markets": 11, "average_oos_max_drawdown_pct": 4.5},
        {"train_fraction": 0.7, "markets_tested": 25, "oos_trades": 40,
         "pooled_profit_factor": 1.2, "oos_win_rate_pct": 52,
         "average_oos_market_return_pct": 1.0,
         "excess_vs_fixed_exposure_buy_hold_pct": 0.2,
         "profitable_markets": 10, "average_oos_max_drawdown_pct": 5.0},
    ]
    costs = {}
    for scenario, pf, ret in (
        ("BASE", 1.3, 2.0),
        ("MODERATE", 1.2, 1.0),
        ("STRESS", 1.1, 0.2),
    ):
        costs[scenario] = {
            "TEST": {
                "pooled_profit_factor": pf,
                "average_oos_market_return_pct": ret,
                "oos_trades": 40,
            }
        }
    return {
        "version": 24,
        "generated_utc": "2026-01-01T00:00:00+00:00",
        "valid_markets": 25,
        "candidate_parameters": [{"name": "TEST", "kind": "momentum"}],
        "walk_forward_fold_robustness": {
            "candidates": {"TEST": {"folds": folds}}
        },
        "cost_sensitivity": costs,
        "qualification": {"TEST": True},
        "history_quality": {},
    }


class V26DiagnosticsTests(unittest.TestCase):
    def test_report_is_research_only_and_keeps_execution_locked(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.json"
            output = Path(tmp) / "output.json"
            source.write_text(json.dumps(sample_report()), encoding="utf-8")
            with patch.object(v26, "SOURCE", source), patch.object(v26, "OUTPUT", output):
                v26.main()
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(result["version"], 26)
            self.assertEqual(result["status"], "REQUIRES_SEPARATE_PAPER_REVIEW")
            self.assertEqual(result["upstream_qualified_count"], 1)
            self.assertEqual(result["ranked_candidates_for_research_only"][0]["name"], "TEST")
            self.assertTrue(result["execution"]["risk_lock"])
            self.assertFalse(result["execution"]["entries_enabled"])
            self.assertFalse(result["execution"]["paper_orders"])
            self.assertFalse(result["execution"]["real_trading"])
            self.assertFalse(result["execution"]["withdrawals"])

    def test_wrong_source_version_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.json"
            output = Path(tmp) / "output.json"
            source.write_text(json.dumps({"version": 25}), encoding="utf-8")
            with patch.object(v26, "SOURCE", source), patch.object(v26, "OUTPUT", output):
                with self.assertRaises(SystemExit):
                    v26.main()


if __name__ == "__main__":
    unittest.main()
