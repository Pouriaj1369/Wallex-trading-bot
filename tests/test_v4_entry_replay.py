import io
import unittest
import urllib.error
from unittest.mock import patch

import auto_trader_v4_entry_replay as replay
from auto_trader_v4_entry_replay import make_scan_points, signal_indices, simulate_market


class EntryReplayTests(unittest.TestCase):
    def test_request_json_retries_transient_network_failure(self):
        response = io.BytesIO(b'{"success": true}')
        with patch.object(replay.urllib.request, "urlopen",
                          side_effect=[urllib.error.URLError("temporary timeout"), response]) as mocked:
            with patch.object(replay.time, "sleep") as sleeper:
                result = replay.request_json("https://example.invalid/test", attempts=2)
        self.assertEqual(result, {"success": True})
        self.assertEqual(mocked.call_count, 2)
        sleeper.assert_called_once_with(1)

    def bars(self, closes):
        out = []
        start = 1_800_000_000  # UTC-aligned 15-minute boundary
        for i, close in enumerate(closes):
            stamp = start + i * 60
            out.append({"t": stamp, "o": close, "h": close * 1.001,
                        "l": close * 0.999, "c": close})
        return out

    def test_only_complete_15m_groups_are_used(self):
        bars = self.bars([100] * 30)
        bars.pop(1)
        self.assertEqual(len(make_scan_points(bars)), 1)

    def test_new_filter_requires_three_rising_observations(self):
        start = 1_800_000_000
        points = [{"t": start + i * 900, "price": 100 + i * 0.04,
                   "open": 100, "high": 101, "low": 99, "close": 100}
                  for i in range(100)]
        # Keep the 24h change below 5%, while the final 30-minute rise
        # clears the 0.1% minimum required by the entry filter.
        points[94]["price"] = 103.80
        points[95]["price"] = 103.87
        points[96]["price"] = 103.94
        _, new, _ = signal_indices(points)
        self.assertGreater(len(new), 0)
        self.assertTrue(all(i >= 2 for i in new))
        self.assertTrue(all(points[i-2]["price"] < points[i-1]["price"] < points[i]["price"]
                            for i in new))


    def test_trend_filter_requires_price_above_rising_ema_stack(self):
        start = 1_800_000_000
        points = [{"t": start + i * 900, "price": 100 + i * 0.02,
                   "open": 100, "high": 101, "low": 99, "close": 100}
                  for i in range(100)]
        # Keep the 24h change in range and create a small, monotonic final push.
        points[97]["price"] = 101.94
        points[98]["price"] = 102.04
        points[99]["price"] = 102.14
        _, base, trend = signal_indices(points)
        self.assertIn(99, base)
        self.assertIn(99, trend)
        # A counter-trend close must not pass the EMA stack.
        points[99]["price"] = 101.70
        _, _, trend_after_reversal = signal_indices(points)
        self.assertNotIn(99, trend_after_reversal)

    def test_missing_exact_24h_anchor_skips_signal(self):
        points = [{"t": i * 900, "price": 100 + i * 0.05,
                   "open": 100, "high": 101, "low": 99, "close": 100}
                  for i in range(100)]
        del points[0]
        _, new, _ = signal_indices(points)
        self.assertNotIn(86_400, [points[i]["t"] for i in new])

    def test_spike_is_rejected_by_new_filter(self):
        points = [{"t": i * 900, "price": 100.0,
                   "open": 100, "high": 101, "low": 99, "close": 100}
                  for i in range(100)]
        points[-3]["price"], points[-2]["price"], points[-1]["price"] = 100, 100.1, 101
        _, new, _ = signal_indices(points)
        self.assertNotIn(99, new)

    def test_entry_fills_at_next_one_minute_open_not_signal_close(self):
        bars = self.bars([100] * 15 + [110] * 15)
        points = make_scan_points(bars)
        self.assertEqual(len(points), 2)
        result = simulate_market(bars, points, [0])
        # Entry is 110 at the next 1m open, then marked at 110 at test end.
        # The approximately 0.2% round-trip fees should create a small loss.
        self.assertEqual(result["trades"], 1)
        self.assertGreater(result["net_pnl_tmn"], -51)
        self.assertLess(result["net_pnl_tmn"], -49)

    def test_missing_next_minute_cancels_pending_entry(self):
        bars = self.bars([100] * 15 + [110] * 15)
        del bars[15]  # The first minute after the completed signal scan is absent.
        points = make_scan_points(bars)
        result = simulate_market(bars, points, [0])
        self.assertEqual(result["trades"], 0)
        self.assertEqual(result["net_pnl_tmn"], 0)

    def test_no_trade_when_signal_index_is_not_reached(self):
        bars = self.bars([100] * 30)
        points = make_scan_points(bars)
        result = simulate_market(bars, points, [5])
        self.assertEqual(result["trades"], 0)
        self.assertEqual(result["net_pnl_tmn"], 0)


if __name__ == "__main__":
    unittest.main()
