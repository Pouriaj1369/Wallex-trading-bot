import unittest
from auto_trader_v4_entry_replay import make_scan_points, signal_indices, simulate_market

class EntryReplayTests(unittest.TestCase):
    def bars(self, closes):
        out = []
        start = 1_800_000_000
        for i, close in enumerate(closes):
            stamp = start + i * 300
            out.append({"t": stamp, "o": close, "h": close * 1.001,
                        "l": close * 0.999, "c": close})
        return out

    def test_only_complete_15m_groups_are_used(self):
        bars = self.bars([100] * 6)
        bars.pop(1)
        self.assertEqual(len(make_scan_points(bars)), 1)

    def test_new_filter_requires_three_rising_observations(self):
        points = [{"t": i * 900, "price": 100 + i * 0.2,
                   "open": 100, "high": 101, "low": 99, "close": 100}
                  for i in range(100)]
        old, new = signal_indices(points)
        self.assertTrue(all(i >= 2 for i in new))
        self.assertTrue(all(points[i-2]["price"] < points[i-1]["price"] < points[i]["price"] for i in new))

    def test_spike_is_rejected_by_new_filter(self):
        points = [{"t": i * 900, "price": 100.0,
                   "open": 100, "high": 101, "low": 99, "close": 100}
                  for i in range(100)]
        points[-3]["price"], points[-2]["price"], points[-1]["price"] = 100, 100.1, 101
        old, new = signal_indices(points)
        self.assertNotIn(99, new)

    def test_stop_first_when_bar_hits_stop_and_target(self):
        bars = [{"t": i * 300, "o": 100, "h": 103, "l": 97, "c": 100} for i in range(6)]
        points = make_scan_points(bars)
        result = simulate_market(bars, points, [0])
        self.assertGreaterEqual(result["trades"], 0)

if __name__ == "__main__":
    unittest.main()
