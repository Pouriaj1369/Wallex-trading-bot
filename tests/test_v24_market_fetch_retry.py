import unittest
import urllib.error
from unittest.mock import patch

import auto_trader_v24


class FetchMarketsRetryTests(unittest.TestCase):
    @patch("auto_trader_v24.time.sleep")
    @patch("auto_trader_v24.request_json")
    def test_retries_transient_timeout_then_returns_symbols(self, request_json, sleep):
        payload = {"success": True, "result": {"symbols": {"BTCTMN": {}}}}
        request_json.side_effect = [TimeoutError("read timed out"), payload]

        result = auto_trader_v24.fetch_markets()

        self.assertEqual(result, {"BTCTMN": {}})
        self.assertEqual(request_json.call_count, 2)
        request_json.assert_any_call(auto_trader_v24.MARKETS_URL, 75)
        sleep.assert_called_once_with(2)

    @patch("auto_trader_v24.time.sleep")
    @patch("auto_trader_v24.request_json")
    def test_does_not_retry_non_retryable_http_error(self, request_json, sleep):
        error = urllib.error.HTTPError(
            auto_trader_v24.MARKETS_URL, 400, "Bad Request", {}, None
        )
        request_json.side_effect = error

        with self.assertRaisesRegex(RuntimeError, "non-retryable HTTP 400"):
            auto_trader_v24.fetch_markets()

        request_json.assert_called_once()
        sleep.assert_not_called()

    @patch("auto_trader_v24.time.sleep")
    @patch("auto_trader_v24.request_json")
    def test_stops_after_five_transient_failures(self, request_json, sleep):
        request_json.side_effect = TimeoutError("read timed out")

        with self.assertRaisesRegex(RuntimeError, "after 5 bounded attempts"):
            auto_trader_v24.fetch_markets()

        self.assertEqual(request_json.call_count, 5)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4, 8, 16])


if __name__ == "__main__":
    unittest.main()
