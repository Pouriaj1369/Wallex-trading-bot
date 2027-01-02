import unittest

import auto_trader_v4 as v4


class V4PriceGuardTests(unittest.TestCase):
    def test_locked_ledger_is_skipped_without_mutation(self):
        state = {"risk_lock": True, "scan_number": 132, "cash_tmn": 1370256.29}
        snapshot = dict(state)
        self.assertTrue(v4.should_skip_locked_scan(state))
        self.assertEqual(state, snapshot)

    def test_unlocked_ledger_may_scan(self):
        self.assertFalse(v4.should_skip_locked_scan({"risk_lock": False}))

    def test_market_data_failure_locks_entries_and_records_error(self):
        state = {"risk_lock": False, "price_data_incomplete": False}
        v4.apply_market_data_failure(state, "Wallex timeout")
        self.assertTrue(state["risk_lock"])
        self.assertTrue(state["price_data_incomplete"])
        self.assertEqual(state["last_market_error"], "Wallex timeout")

    def test_missing_position_price_is_detected(self):
        positions = {"BTCTMN": {"buy_price": 100}, "ETHTMN": {"buy_price": 50}}
        self.assertEqual(
            v4.missing_position_prices(positions, {"BTCTMN": 110}),
            ["ETHTMN"],
        )

    def test_nonpositive_price_is_missing(self):
        positions = {"BTCTMN": {"buy_price": 100}}
        self.assertEqual(
            v4.missing_position_prices(positions, {"BTCTMN": 0}),
            ["BTCTMN"],
        )

    def test_missing_mark_sets_sticky_risk_lock(self):
        state = {"positions": {"BTCTMN": {"buy_price": 100}},
                 "risk_lock": False, "price_data_incomplete": False}
        missing = v4.apply_price_data_guard(state, {})
        self.assertEqual(missing, ["BTCTMN"])
        self.assertTrue(state["risk_lock"])
        self.assertTrue(state["price_data_incomplete"])

    def test_valid_marks_do_not_unlock_existing_risk_lock(self):
        state = {"positions": {"BTCTMN": {"buy_price": 100}},
                 "risk_lock": True, "price_data_incomplete": True}
        self.assertEqual(
            v4.apply_price_data_guard(state, {"BTCTMN": 105}), []
        )
        self.assertTrue(state["risk_lock"])

    def test_empty_positions_do_not_trigger_guard(self):
        state = {"positions": {}, "risk_lock": False,
                 "price_data_incomplete": False}
        self.assertEqual(v4.apply_price_data_guard(state, {}), [])
        self.assertFalse(state["risk_lock"])


if __name__ == "__main__":
    unittest.main()
