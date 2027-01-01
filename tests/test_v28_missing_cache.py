import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import auto_trader_v28_portfolio as v28


class V28MissingCacheTests(unittest.TestCase):
    def test_missing_v24_cache_writes_blocked_report_without_crashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "missing-candles.json"
            output = root / "v28-report.json"
            with patch.object(v28, "CACHE", cache), patch.object(v28, "OUTPUT", output):
                v28.main()
            self.assertTrue(output.exists())
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "BLOCKED_MISSING_INPUT")
            self.assertEqual(report["candidate_count"], 0)
            self.assertFalse(report["execution"]["real_trading"])
            self.assertFalse(report["execution"]["paper_orders"])
            self.assertFalse(report["execution"]["withdrawals"])
            self.assertTrue(report["execution"]["risk_lock"])


if __name__ == "__main__":
    unittest.main()
