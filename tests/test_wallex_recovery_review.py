import unittest
import wallex_recovery_review as review


class RecoveryReviewTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "trading_enabled": False, "withdrawals_enabled": False,
            "emergency_stop": True, "paper_max_total_drawdown_tmn": 75000,
            "stop_loss_percent": 1.5,
        }

    def test_breached_drawdown_stays_blocked_and_never_resets_lock(self):
        state = {
            "initial_tmn": 1500000, "cash_tmn": 1370000, "risk_lock": True,
            "trade_history": [
                {"action": "PAPER_BUY", "symbol": "AAA"},
                {"action": "PAPER_SELL", "symbol": "AAA", "profit_tmn": -130000,
                 "net_percent": -13, "reason": "STOP_LOSS", "time": "2027-01-01T00:00:00Z"},
            ],
        }
        report = review.build_report(self.config, state)
        self.assertEqual(report["status"], "BLOCKED_REVIEW_REQUIRED")
        self.assertTrue(report["execution"]["risk_lock_reset"] is False)
        self.assertEqual(report["summary"]["drawdown_tmn"], 130000)
        self.assertEqual(report["summary"]["ledger_reconciliation_error_tmn"], 0)
        self.assertEqual(report["summary"]["stop_losses_beyond_1_5x_configured_limit"], 1)

    def test_unlocked_hard_limit_breach_is_failure(self):
        state = {"initial_tmn": 1500000, "cash_tmn": 1400000, "risk_lock": False, "trade_history": []}
        report = review.build_report(self.config, state)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("without active risk lock" in x for x in report["failures"]))

    def test_live_trading_flag_is_rejected(self):
        config = dict(self.config, trading_enabled=True)
        state = {"initial_tmn": 100, "cash_tmn": 100, "risk_lock": False, "trade_history": []}
        report = review.build_report(config, state)
        self.assertEqual(report["status"], "FAIL")
        self.assertIn("Real trading must remain disabled", report["failures"])

    def test_ledger_mismatch_is_rejected(self):
        state = {"initial_tmn": 1000, "cash_tmn": 900, "risk_lock": True,
                 "trade_history": [{"action": "PAPER_SELL", "profit_tmn": -50, "net_percent": -5}]}
        report = review.build_report(self.config, state)
        self.assertTrue(any("does not reconcile" in x for x in report["failures"]))


if __name__ == "__main__":
    unittest.main()
