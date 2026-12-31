import unittest
from datetime import datetime, timedelta, timezone

import auto_trader_v4 as v4


class V4EntryFilterTests(unittest.TestCase):
    def setUp(self):
        self.t0 = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
        self.market = {"symbol": "BTCTMN", "price": 100.0, "change": 1.0,
                       "volume": 900_000_000, "quote": "TMN"}

    def observe(self, state, price, minute):
        market = dict(self.market, price=price)
        return v4.build_entry_candidates(
            {"BTCTMN": market}, state,
            self.t0 + timedelta(minutes=minute)
        )

    def test_requires_three_separate_observations(self):
        state = {"entry_observations": {}}
        self.assertEqual(self.observe(state, 100.0, 0), [])
        self.assertEqual(self.observe(state, 100.3, 15), [])
        self.assertEqual(len(self.observe(state, 100.6, 30)), 1)

    def test_rejects_single_scan_spike(self):
        state = {"entry_observations": {}}
        self.observe(state, 100.0, 0)
        self.observe(state, 100.2, 15)
        self.assertEqual(self.observe(state, 101.0, 30), [])

    def test_rejects_non_monotonic_prices(self):
        state = {"entry_observations": {}}
        self.observe(state, 100.0, 0)
        self.observe(state, 100.5, 15)
        self.assertEqual(self.observe(state, 100.3, 30), [])

    def test_rejects_stale_observation_chain(self):
        state = {"entry_observations": {}}
        self.observe(state, 100.0, 0)
        self.observe(state, 100.3, 15)
        self.assertEqual(self.observe(state, 100.6, 90), [])

    def test_does_not_count_runs_less_than_five_minutes_apart(self):
        state = {"entry_observations": {}}
        self.observe(state, 100.0, 0)
        self.assertEqual(self.observe(state, 100.3, 1), [])
        self.assertEqual(len(state["entry_observations"]["BTCTMN"]), 1)

    def test_rejects_excessive_24h_momentum(self):
        state = {"entry_observations": {}}
        market = dict(self.market, change=7.0)
        v4.build_entry_candidates({"BTCTMN": market}, state, self.t0)
        self.assertEqual(state["entry_observations"], {})

    def test_usdt_markets_are_never_entry_candidates(self):
        state = {"entry_observations": {}}
        market = dict(self.market, quote="USDT")
        self.assertEqual(v4.build_entry_candidates({"BTCUSDT": market}, state, self.t0), [])


if __name__ == "__main__":
    unittest.main()
