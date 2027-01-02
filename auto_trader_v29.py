import json
import math
import time
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

# WALLEX AUTO TRADER V29
# Four-hour long-history, market-regime and transaction-cost robustness research.
# Public OHLC only. No private API, orders, paper ledger writes, or auto-unlock.

MARKETS_URL = "https://api.wallex.ir/v1/markets"
HISTORY_URL = "https://api.wallex.ir/v1/udf/history"
REPORT_FILE = Path("auto_trader_v29_report.json")
LOOKBACK_DAYS = 730
RESOLUTION = "60"  # Fetch hourly candles; aggregate locally to 4h.
RAW_BAR_SECONDS = 3600
BAR_SECONDS = 4 * 3600
TIMEOUT = 10
PAUSE = 0.12
MIN_QUOTE_VOLUME_TMN = 1_000_000_000
# Keep the universe broad enough for cross-market validation while bounding API calls.
MAX_MARKETS = 25
MAX_SYMBOL_FETCH_SECONDS = 300
HISTORY_CHUNK_BARS = 650  # Stay below the exchange history endpoint response cap.
MAX_POSITION_EQUITY_FRACTION = 0.25
MAX_RISK_PER_TRADE_FRACTION = 0.005
MIN_CANDLES = 3700
MIN_COVERAGE_DAYS = 700
MIN_CANDLE_DENSITY = 0.95
MAX_GAP_HOURS = 24
MAX_LATEST_CANDLE_AGE_HOURS = 8
TRAIN_FRACTION = 0.70
BASE_FEE = 0.003
BASE_SLIPPAGE = 0.002
COST_SCENARIOS = [
    {"name": "BASE", "fee": 0.003, "slippage": 0.002},
    {"name": "MODERATE", "fee": 0.005, "slippage": 0.003},
    {"name": "STRESS", "fee": 0.0075, "slippage": 0.005},
]
STOP_LOSS = 0.02
TAKE_PROFIT = 0.04
MAX_HOLD_BARS = 36
RISK_FRACTION = MAX_RISK_PER_TRADE_FRACTION  # self-test sizing must match V29 risk model
START_EQUITY = 100_000.0
BENCHMARK_EXPOSURE = 0.50
EXCLUDED = {"USDT", "USDC", "DAI", "EUR", "TRY"}

# Fixed ex ante; no parameter selection based on final OOS.
CANDIDATES = [
    {"name": "PULLBACK_EMA_12_36_RSI_40_62", "kind": "pullback", "fast": 12, "slow": 36, "rsi_low": 40, "rsi_high": 62, "trend": True, "rising_trend": True, "stop_loss": 0.02, "take_profit": 0.05, "max_hold_bars": 72},
    {"name": "PULLBACK_EMA_20_50_RSI_42_65", "kind": "pullback", "fast": 20, "slow": 50, "rsi_low": 42, "rsi_high": 65, "trend": True, "rising_trend": True, "stop_loss": 0.025, "take_profit": 0.06, "max_hold_bars": 72},
    {"name": "MOMENTUM_EMA_12_36_BREAK_20", "kind": "momentum", "fast": 12, "slow": 36, "window": 20, "rsi_low": 52, "rsi_high": 72, "trend": True, "rising_trend": True, "stop_loss": 0.025, "take_profit": 0.06, "max_hold_bars": 72},
    {"name": "MOMENTUM_EMA_20_50_BREAK_30", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 50, "rsi_high": 75, "trend": True, "rising_trend": True, "stop_loss": 0.03, "take_profit": 0.075, "max_hold_bars": 96},
    {"name": "DONCHIAN_30_TREND", "kind": "donchian", "window": 30, "rsi_low": 48, "rsi_high": 70, "trend": True, "rising_trend": True, "stop_loss": 0.025, "take_profit": 0.06, "max_hold_bars": 72},
    {"name": "DONCHIAN_40_TREND", "kind": "donchian", "window": 40, "rsi_low": 48, "rsi_high": 72, "trend": True, "rising_trend": True, "stop_loss": 0.03, "take_profit": 0.075, "max_hold_bars": 96},
    # Experimental anti-chop variant: require a strong directional market before breakout entry.
    {"name": "MOMENTUM_EMA_20_50_BREAK_30_ADX25", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 50, "rsi_high": 75, "trend": True, "rising_trend": True, "adx_min": 25, "stop_loss": 0.03, "take_profit": 0.075, "max_hold_bars": 96},
    # Trend-following exit experiment: no fixed target; trail only after +2% favorable excursion.
    {"name": "MOMENTUM_EMA_20_50_BREAK_30_ADX25_TRAIL25", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 50, "rsi_high": 75, "trend": True, "rising_trend": True, "adx_min": 25, "stop_loss": 0.03, "take_profit": None, "trailing_activation": 0.02, "trailing_distance": 0.025, "max_hold_bars": 120},
    # Broader, pre-registered variants test whether the original RSI/ADX gates were too restrictive.
    {"name": "PULLBACK_EMA_12_36_RSI_35_68_ADX18", "kind": "pullback", "fast": 12, "slow": 36, "rsi_low": 35, "rsi_high": 68, "trend": True, "rising_trend": True, "adx_min": 18, "stop_loss": 0.02, "take_profit": 0.05, "max_hold_bars": 72},
    {"name": "PULLBACK_EMA_20_50_RSI_38_68_ADX20", "kind": "pullback", "fast": 20, "slow": 50, "rsi_low": 38, "rsi_high": 68, "trend": True, "rising_trend": True, "adx_min": 20, "stop_loss": 0.025, "take_profit": 0.06, "max_hold_bars": 96},
    {"name": "MOMENTUM_EMA_20_50_BREAK_20_ADX18", "kind": "momentum", "fast": 20, "slow": 50, "window": 20, "rsi_low": 48, "rsi_high": 75, "trend": True, "rising_trend": True, "adx_min": 18, "stop_loss": 0.025, "take_profit": 0.06, "max_hold_bars": 96},
    {"name": "DONCHIAN_20_TREND_ADX18", "kind": "donchian", "window": 20, "rsi_low": 45, "rsi_high": 72, "trend": True, "rising_trend": True, "adx_min": 18, "stop_loss": 0.025, "take_profit": 0.055, "max_hold_bars": 72},
    # Long-term regime confirmation experiment: require price and EMA200 to trend upward.
    {"name": "MOMENTUM_EMA_20_50_BREAK_30_ADX25_EMA200", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 50, "rsi_high": 75, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "stop_loss": 0.03, "take_profit": 0.075, "max_hold_bars": 96},
    # Avoid chasing a breakout after a large opening gap.
    {"name": "MOMENTUM_EMA_20_50_BREAK_30_ADX25_GAP_FILTER_1P0", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 50, "rsi_high": 75, "trend": True, "rising_trend": True, "adx_min": 25, "stop_loss": 0.03, "take_profit": 0.075, "max_hold_bars": 96, "max_entry_gap_pct": 0.01},
    # New V29 tests: stricter directional strength plus long-term regime confirmation.
    {"name": "MOMENTUM_EMA_20_50_BREAK_30_ADX30_EMA200", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 30, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120},
    {"name": "PULLBACK_EMA_20_50_RSI_42_65_ADX25_EMA200", "kind": "pullback", "fast": 20, "slow": 50, "rsi_low": 42, "rsi_high": 65, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "stop_loss": 0.02, "take_profit": 0.06, "max_hold_bars": 96},
    {"name": "DONCHIAN_40_ADX25_EMA200", "kind": "donchian", "window": 40, "rsi_low": 48, "rsi_high": 70, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "stop_loss": 0.025, "take_profit": 0.07, "max_hold_bars": 120},
    # V29: ADX measures strength, not direction. Require positive directional movement dominance.
    {"name": "MOMENTUM_ADX30_EMA200_DI_PLUS_RSI55", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 55, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 30, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120},
    {"name": "MOMENTUM_ADX25_EMA200_DI_PLUS_RSI50", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120},
    {"name": "MOMENTUM_ADX30_EMA200_DI_PLUS_RSI55_TIGHT_STOP", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 55, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 30, "directional": True, "stop_loss": 0.02, "take_profit": 0.07, "max_hold_bars": 96},
    {"name": "DONCHIAN_ADX30_EMA200_DI_PLUS_RSI55", "kind": "donchian", "window": 40, "rsi_low": 55, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 30, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120},
    # V29 exit research: ATR-scaled risk avoids using one fixed percentage across very different volatilities.
    {"name": "DONCHIAN_DI_ATR18_TARGET36", "kind": "donchian", "window": 40, "rsi_low": 52, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "atr_stop_multiple": 1.8, "atr_target_multiple": 3.6, "max_hold_bars": 120},
    {"name": "DONCHIAN_DI_ATR22_TARGET55", "kind": "donchian", "window": 40, "rsi_low": 52, "rsi_high": 75, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "atr_stop_multiple": 2.2, "atr_target_multiple": 5.5, "max_hold_bars": 144},
    {"name": "MOMENTUM_DI_ATR20_EMA20_EXIT", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 52, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "atr_stop_multiple": 2.0, "atr_target_multiple": 5.0, "exit_below_ema": 20, "max_hold_bars": 144},
    {"name": "DONCHIAN_DI_ATR20_TRAIL25", "kind": "donchian", "window": 40, "rsi_low": 52, "rsi_high": 75, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "atr_stop_multiple": 2.0, "atr_trailing_multiple": 2.5, "max_hold_bars": 168},
    # V29: OHLC-only entry quality gates, pre-registered before final holdout evaluation.
    {"name": "DONCHIAN_DI_CLOSE70_MAXEXT15", "kind": "donchian", "window": 40, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120, "min_close_location": 0.70, "max_ema_distance_pct": 1.5},
    {"name": "DONCHIAN_DI_CLOSE60_MAXEXT10", "kind": "donchian", "window": 40, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120, "min_close_location": 0.60, "max_ema_distance_pct": 1.0},
    {"name": "DONCHIAN_DI_ATR_CAP_CLOSE65", "kind": "donchian", "window": 40, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120, "min_close_location": 0.65, "max_atr_pct": 2.5},
    {"name": "MOMENTUM_DI_SLOPE015_CLOSE65", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120, "min_close_location": 0.65, "min_trend_slope_pct": 0.15},
    {"name": "DONCHIAN_DI_SLOPE015_MAXEXT15", "kind": "donchian", "window": 40, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120, "min_trend_slope_pct": 0.15, "max_ema_distance_pct": 1.5},
    {"name": "DONCHIAN_DI_VOLCAP_CLOSE70_EXT10", "kind": "donchian", "window": 40, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120, "min_close_location": 0.70, "max_ema_distance_pct": 1.0, "max_atr_pct": 2.5},
    # V29: enter after a confirmed breakout retests and reclaims prior resistance (avoid chasing extension).
    {"name": "BREAKOUT_RETEST_20_5_TOL03", "kind": "breakout_retest", "window": 20, "breakout_window": 5, "retest_tolerance": 0.003, "rsi_low": 48, "rsi_high": 68, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 18, "directional": True, "stop_loss": 0.02, "take_profit": 0.05, "max_hold_bars": 72},
    {"name": "BREAKOUT_RETEST_20_5_TOL06", "kind": "breakout_retest", "window": 20, "breakout_window": 5, "retest_tolerance": 0.006, "rsi_low": 48, "rsi_high": 68, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 18, "directional": True, "stop_loss": 0.02, "take_profit": 0.05, "max_hold_bars": 72},
    {"name": "BREAKOUT_RETEST_30_8_TOL03", "kind": "breakout_retest", "window": 30, "breakout_window": 8, "retest_tolerance": 0.003, "rsi_low": 50, "rsi_high": 70, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 20, "directional": True, "stop_loss": 0.025, "take_profit": 0.06, "max_hold_bars": 96},
    {"name": "BREAKOUT_RETEST_30_8_TOL06", "kind": "breakout_retest", "window": 30, "breakout_window": 8, "retest_tolerance": 0.006, "rsi_low": 50, "rsi_high": 70, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 20, "directional": True, "stop_loss": 0.025, "take_profit": 0.06, "max_hold_bars": 96},
    # V29: cost-aware break-even stop activates only after a completed candle reaches the R threshold.
    {"name": "DONCHIAN_DI_CLOSE70_BE075R", "kind": "donchian", "window": 40, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120, "min_close_location": 0.70, "max_ema_distance_pct": 1.5, "break_even_r": 0.75},
    {"name": "DONCHIAN_DI_CLOSE70_BE100R", "kind": "donchian", "window": 40, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120, "min_close_location": 0.70, "max_ema_distance_pct": 1.5, "break_even_r": 1.0},
    {"name": "MOMENTUM_DI_SLOPE015_BE075R", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120, "min_close_location": 0.65, "min_trend_slope_pct": 0.15, "break_even_r": 0.75},
    {"name": "MOMENTUM_DI_SLOPE015_BE100R", "kind": "momentum", "fast": 20, "slow": 50, "window": 30, "rsi_low": 50, "rsi_high": 72, "trend": True, "rising_trend": True, "long_trend": True, "adx_min": 25, "directional": True, "stop_loss": 0.025, "take_profit": 0.08, "max_hold_bars": 120, "min_close_location": 0.65, "min_trend_slope_pct": 0.15, "break_even_r": 1.0},
    # V29 exploratory mean-reversion family: buy a confirmed reclaim of the lower Bollinger band
    # only while the long-term regime remains bullish; exit on recovery above EMA20.
    {"name": "MEANREV_BB20_2_RSI30_42_EMA200", "kind": "mean_reversion", "band_period": 20, "band_std": 2.0, "rsi_low": 30, "rsi_high": 42, "long_trend": True, "stop_loss": 0.025, "take_profit": None, "exit_above_ema": 20, "max_hold_bars": 48},
    {"name": "MEANREV_BB20_18_RSI32_45_EMA200", "kind": "mean_reversion", "band_period": 20, "band_std": 1.8, "rsi_low": 32, "rsi_high": 45, "long_trend": True, "stop_loss": 0.025, "take_profit": None, "exit_above_ema": 20, "max_hold_bars": 48},
    {"name": "MEANREV_BB30_2_RSI30_42_EMA200", "kind": "mean_reversion", "band_period": 30, "band_std": 2.0, "rsi_low": 30, "rsi_high": 42, "long_trend": True, "stop_loss": 0.03, "take_profit": None, "exit_above_ema": 20, "max_hold_bars": 60},
    {"name": "MEANREV_BB20_2_RSI35_48_EMA200", "kind": "mean_reversion", "band_period": 20, "band_std": 2.0, "rsi_low": 35, "rsi_high": 48, "long_trend": True, "stop_loss": 0.02, "take_profit": None, "exit_above_ema": 20, "max_hold_bars": 36}
]


def request_json(url, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": "Wallex-AutoTrader-V22-Research", "Accept": "application/json", "Connection": "close"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_markets():
    # Wallex public market metadata occasionally stalls or rate-limits. Retry only
    # transient transport/server failures; fail immediately on invalid payloads
    # and client-side HTTP errors. Never substitute cached or fabricated markets.
    # GitHub-hosted runners can experience transient DNS/TLS/connect stalls
    # to the exchange. Use a longer bounded retry window for this metadata call.
    # No cached or synthetic market universe is ever substituted.
    attempts = 5
    delays = (5, 10, 20, 30)
    last = None
    for attempt in range(1, attempts + 1):
        try:
            data = request_json(MARKETS_URL, 60)
            if not isinstance(data, dict) or not data.get("success"):
                raise RuntimeError("Market endpoint returned an invalid/unsuccessful payload")
            result = data.get("result")
            symbols = result.get("symbols") if isinstance(result, dict) else None
            if not isinstance(symbols, dict) or not symbols:
                raise RuntimeError("Market endpoint returned no valid symbols")
            return symbols
        except urllib.error.HTTPError as exc:
            last = exc
            retryable = exc.code in (408, 425, 429) or 500 <= exc.code <= 599
            if not retryable:
                raise RuntimeError(f"Market fetch failed with non-retryable HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last = exc
        except RuntimeError:
            # A structurally invalid or unsuccessful API response is not a
            # transient network failure; do not waste retries on bad data.
            raise
        if attempt < attempts:
            delay = delays[attempt - 1]
            print(f"MARKET TRANSIENT RETRY {attempt}/{attempts}; next timeout=60s; waiting {delay}s: {last}", flush=True)
            time.sleep(delay)
    raise RuntimeError(f"Market fetch failed after {attempts} bounded attempts: {last}") from last


def select_markets(raw):
    rows = []
    for symbol, item in raw.items():
        if not symbol.endswith("TMN") or symbol[:-3] in EXCLUDED:
            continue
        stats = item.get("stats") or {}
        try:
            price = float(stats.get("lastPrice") or 0)
            volume = float(stats.get("24h_quoteVolume") or 0)
        except (TypeError, ValueError):
            continue
        if price > 0 and volume >= MIN_QUOTE_VOLUME_TMN:
            rows.append((symbol, volume))
    rows.sort(key=lambda x: x[1], reverse=True)
    return [s for s, _ in rows[:MAX_MARKETS]]


def parse_history_response(data, end_time):
    """Validate a Wallex UDF history payload and return real, completed hourly candles."""
    if not isinstance(data, dict):
        raise RuntimeError("Malformed history response")
    status = data.get("s")
    if status == "no_data":
        return []
    if status != "ok":
        raise RuntimeError(str(data.get("errmsg", status or "missing history status"))[:120])

    fields = [data.get(key) for key in ("t", "o", "h", "l", "c")]
    if not all(isinstance(values, list) for values in fields):
        raise RuntimeError("Malformed OHLC arrays")
    if len({len(values) for values in fields}) != 1:
        raise RuntimeError("Mismatched OHLC array lengths")

    parsed = []
    for values in zip(*fields):
        try:
            stamp, opn, high, low, close = values
            stamp = int(stamp)
            opn, high, low, close = map(float, (opn, high, low, close))
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError("Invalid candle value") from exc
        if stamp < 0 or stamp % RAW_BAR_SECONDS:
            raise RuntimeError("Invalid candle timestamp alignment")
        if min(opn, high, low, close) <= 0:
            raise RuntimeError("Non-positive OHLC price")
        if high < max(opn, close, low) or low > min(opn, close, high):
            raise RuntimeError("Invalid OHLC price range")
        # Exclude the currently-forming hourly candle; it is not historical data.
        if stamp + RAW_BAR_SECONDS <= end_time:
            parsed.append({"t": stamp, "o": opn, "h": high, "l": low, "c": close})
    return parsed


def fetch_ohlc(symbol):
    # Fetch every bounded page. A failed page invalidates the symbol rather than
    # allowing a partial history to masquerade as a complete backtest dataset.
    end_time = (int(time.time()) // RAW_BAR_SECONDS) * RAW_BAR_SECONDS
    start_time = end_time - LOOKBACK_DAYS * 86400
    chunk_seconds = HISTORY_CHUNK_BARS * RAW_BAR_SECONDS
    chunk_step = chunk_seconds - 2 * RAW_BAR_SECONDS
    candles_by_time = {}
    cursor = start_time
    chunk_total = (LOOKBACK_DAYS * 86400 + chunk_step - 1) // chunk_step
    chunk_index = 0
    fetch_started = time.monotonic()

    while cursor < end_time:
        if time.monotonic() - fetch_started >= MAX_SYMBOL_FETCH_SECONDS:
            detail = f"symbol fetch budget exceeded ({MAX_SYMBOL_FETCH_SECONDS}s) at chunk {chunk_index}/{chunk_total}"
            print(f"HISTORY BUDGET EXCEEDED {symbol}: {detail}", flush=True)
            return "FETCH_ERROR", [], detail

        chunk_end = min(cursor + chunk_seconds, end_time)
        params = urllib.parse.urlencode({
            "symbol": symbol,
            "resolution": RESOLUTION,
            "from": cursor,
            "to": chunk_end
        })
        url = HISTORY_URL + "?" + params
        chunk_index += 1
        print(f"HISTORY PROGRESS {symbol}: chunk {chunk_index}/{chunk_total}", flush=True)

        chunk_candles = None
        last_error = None
        for attempt in range(1, 4):
            if time.monotonic() - fetch_started >= MAX_SYMBOL_FETCH_SECONDS:
                last_error = f"symbol fetch budget exceeded before chunk {chunk_index}"
                break
            try:
                candidate = request_json(url, TIMEOUT)
                chunk_candles = parse_history_response(candidate, end_time)
                break
            except urllib.error.HTTPError as exc:
                last_error = f"HTTP {exc.code}"
                retryable = exc.code in (408, 425, 429) or 500 <= exc.code <= 599
                if not retryable:
                    break
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = f"network error: {str(exc)[:100]}"
            except (RuntimeError, ValueError, TypeError) as exc:
                # A malformed or structurally invalid payload is not retryable.
                last_error = f"invalid response: {str(exc)[:120]}"
                break

            if attempt < 3 and time.monotonic() - fetch_started < MAX_SYMBOL_FETCH_SECONDS:
                time.sleep(attempt * 0.5)

        if chunk_candles is None:
            detail = f"chunk {chunk_index}/{chunk_total} failed after bounded retries: {last_error or 'unknown error'}"
            print(f"HISTORY FETCH FAILED {symbol}: {detail}", flush=True)
            return "FETCH_ERROR", [], detail

        for candle in chunk_candles:
            candles_by_time[candle["t"]] = candle

        cursor = min(cursor + chunk_step, end_time)
        print(
            f"HISTORY CHUNK DONE {symbol}: {chunk_index}/{chunk_total}; "
            f"candles={len(candles_by_time)}",
            flush=True,
        )
        if cursor < end_time:
            time.sleep(PAUSE)

    if cursor < end_time:
        return "FETCH_ERROR", [], f"incomplete pagination: stopped at {cursor}, expected {end_time}"

    hourly = [candles_by_time[t] for t in sorted(candles_by_time)]
    if not hourly:
        return "FETCH_ERROR", [], "No hourly candles returned"

    # Aggregate only complete UTC-aligned 4h bars; never synthesize missing OHLC.
    buckets = {}
    for bar in hourly:
        bucket = (bar["t"] // BAR_SECONDS) * BAR_SECONDS
        buckets.setdefault(bucket, []).append(bar)

    candles = []
    incomplete_buckets = 0
    for bucket in sorted(buckets):
        group = sorted(buckets[bucket], key=lambda x: x["t"])
        expected = [bucket + i * RAW_BAR_SECONDS for i in range(4)]
        if len(group) != 4 or [x["t"] for x in group] != expected:
            incomplete_buckets += 1
            continue
        candles.append({
            "t": bucket,
            "o": group[0]["o"],
            "h": max(x["h"] for x in group),
            "l": min(x["l"] for x in group),
            "c": group[-1]["c"],
        })

    if not candles:
        detail = f"No complete 4-hour bars; hourly={len(hourly)}; incomplete_buckets={incomplete_buckets}"
        return "FETCH_ERROR", [], detail

    print(
        f"HISTORY AGGREGATED {symbol}: hourly={len(hourly)}; "
        f"four_hour={len(candles)}; incomplete_buckets={incomplete_buckets}",
        flush=True,
    )
    detail = f"hourly={len(hourly)}; incomplete_4h_buckets={incomplete_buckets}"
    return "OK", candles, detail

def ema(values, period):
    if len(values) < period:
        return None
    alpha = 2.0 / (period + 1)
    value = sum(values[:period]) / period
    for x in values[period:]:
        value = alpha * x + (1 - alpha) * value
    return value


def rsi(values, period=14):
    if len(values) <= period:
        return None
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period
    for i in range(period, len(changes)):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
    if avg_l == 0:
        return 100.0
    return 100 - 100 / (1 + avg_g / avg_l)


def adx_series(candles, period=14):
    """Wilder ADX; values are unavailable until a full initial ADX window exists."""
    n = len(candles)
    out = [None] * n
    if n <= period * 2:
        return out
    tr, plus_dm, minus_dm = [0.0] * n, [0.0] * n, [0.0] * n
    for i in range(1, n):
        up = candles[i]["h"] - candles[i - 1]["h"]
        down = candles[i - 1]["l"] - candles[i]["l"]
        plus_dm[i] = up if up > down and up > 0 else 0.0
        minus_dm[i] = down if down > up and down > 0 else 0.0
        tr[i] = max(
            candles[i]["h"] - candles[i]["l"],
            abs(candles[i]["h"] - candles[i - 1]["c"]),
            abs(candles[i]["l"] - candles[i - 1]["c"])
        )
    sm_tr = sum(tr[1:period + 1])
    sm_plus = sum(plus_dm[1:period + 1])
    sm_minus = sum(minus_dm[1:period + 1])
    dx_values = []
    for i in range(period, n):
        if i > period:
            sm_tr = sm_tr - sm_tr / period + tr[i]
            sm_plus = sm_plus - sm_plus / period + plus_dm[i]
            sm_minus = sm_minus - sm_minus / period + minus_dm[i]
        pdi = 100.0 * sm_plus / sm_tr if sm_tr else 0.0
        mdi = 100.0 * sm_minus / sm_tr if sm_tr else 0.0
        denom = pdi + mdi
        dx = 100.0 * abs(pdi - mdi) / denom if denom else 0.0
        dx_values.append(dx)
        if len(dx_values) == period:
            out[i] = sum(dx_values) / period
        elif len(dx_values) > period and out[i - 1] is not None:
            out[i] = (out[i - 1] * (period - 1) + dx) / period
    return out


def directional_positive_series(candles, period=14):
    """Wilder +DI/-DI direction filter; True only when positive DI dominates."""
    n = len(candles)
    out = [None] * n
    if n <= period:
        return out
    tr = [0.0] * n
    plus_dm = [0.0] * n
    minus_dm = [0.0] * n
    for i in range(1, n):
        up = candles[i]["h"] - candles[i - 1]["h"]
        down = candles[i - 1]["l"] - candles[i]["l"]
        plus_dm[i] = up if up > down and up > 0 else 0.0
        minus_dm[i] = down if down > up and down > 0 else 0.0
        tr[i] = max(candles[i]["h"] - candles[i]["l"],
                    abs(candles[i]["h"] - candles[i - 1]["c"]),
                    abs(candles[i]["l"] - candles[i - 1]["c"]))
    sm_tr = sum(tr[1:period + 1])
    sm_plus = sum(plus_dm[1:period + 1])
    sm_minus = sum(minus_dm[1:period + 1])
    for i in range(period, n):
        if i > period:
            sm_tr = sm_tr - sm_tr / period + tr[i]
            sm_plus = sm_plus - sm_plus / period + plus_dm[i]
            sm_minus = sm_minus - sm_minus / period + minus_dm[i]
        plus_di = 100.0 * sm_plus / sm_tr if sm_tr else 0.0
        minus_di = 100.0 * sm_minus / sm_tr if sm_tr else 0.0
        out[i] = plus_di > minus_di
    return out


def atr_series(candles, period=14):
    """Wilder ATR in price units; uses only candles available at each index."""
    n = len(candles)
    out = [None] * n
    if n <= period:
        return out
    tr = [0.0] * n
    for i in range(1, n):
        tr[i] = max(candles[i]["h"] - candles[i]["l"],
                    abs(candles[i]["h"] - candles[i - 1]["c"]),
                    abs(candles[i]["l"] - candles[i - 1]["c"]))
    value = sum(tr[1:period + 1]) / period
    out[period] = value
    for i in range(period + 1, n):
        value = (value * (period - 1) + tr[i]) / period
        out[i] = value
    return out



def entry_quality_pass(candles, i, cfg, atr_value=None, trend_value=None, prior_trend_value=None):
    """Pre-registered OHLC-only entry quality gates; all inputs end at signal candle i."""
    if cfg.get("max_atr_pct") is not None:
        if atr_value is None or atr_value <= 0 or atr_value / candles[i]["c"] * 100 > cfg["max_atr_pct"]:
            return False
    if cfg.get("min_close_location") is not None:
        bar = candles[i]
        span = bar["h"] - bar["l"]
        location = (bar["c"] - bar["l"]) / span if span > 0 else 0.5
        if location < cfg["min_close_location"]:
            return False
    if cfg.get("max_ema_distance_pct") is not None:
        if trend_value is None or trend_value <= 0:
            return False
        if (candles[i]["c"] / trend_value - 1) * 100 > cfg["max_ema_distance_pct"]:
            return False
    if cfg.get("min_trend_slope_pct") is not None:
        if trend_value is None or prior_trend_value is None or prior_trend_value <= 0:
            return False
        if (trend_value / prior_trend_value - 1) * 100 < cfg["min_trend_slope_pct"]:
            return False
    return True

def breakout_retest_signal(candles, i, cfg):
    """Prior resistance break followed by a controlled retest and bullish reclaim."""
    window, confirmation = cfg["window"], cfg.get("breakout_window", 5)
    if i < window + confirmation + 1:
        return False
    level = max(x["h"] for x in candles[i-window-confirmation:i-confirmation])
    broke_out = any(candles[k]["c"] > level for k in range(i-confirmation, i))
    bar = candles[i]
    return (broke_out and bar["l"] <= level * (1 + cfg.get("retest_tolerance", 0.005))
            and bar["c"] >= level and bar["c"] > bar["o"])


def bollinger_lower_series(values, period=20, deviations=2.0):
    """Population-standard-deviation lower Bollinger band, using completed closes only."""
    out = [None] * len(values)
    for i in range(period - 1, len(values)):
        window = values[i - period + 1:i + 1]
        mean = sum(window) / period
        variance = sum((x - mean) ** 2 for x in window) / period
        out[i] = mean - deviations * math.sqrt(variance)
    return out


def make_signal(candles, i, cfg):
    closes = [x["c"] for x in candles[:i + 1]]
    if len(closes) < max(60, cfg.get("window", 0) + 2):
        return False
    strength = rsi(closes, 14)
    if strength is None or not cfg["rsi_low"] <= strength <= cfg["rsi_high"]:
        return False
    if cfg.get("adx_min") is not None:
        adx = adx_series(candles[:i + 1], 14)[-1]
        if adx is None or adx < cfg["adx_min"]:
            return False
    if cfg.get("directional") and directional_positive_series(candles[:i + 1], 14)[-1] is not True:
        return False
    if cfg.get("trend"):
        trend50 = ema(closes, 50)
        if trend50 is None or closes[-1] <= trend50:
            return False
        if cfg.get("rising_trend"):
            prior_trend = ema(closes[:-12], 50) if len(closes) >= 62 else None
            if prior_trend is None or trend50 <= prior_trend:
                return False
    if cfg.get("long_trend"):
        current_long = ema(closes, 200)
        prior_long = ema(closes[:-24], 200) if len(closes) >= 224 else None
        if current_long is None or prior_long is None or closes[-1] <= current_long or current_long <= prior_long:
            return False
    atr_value = atr_series(candles[:i + 1], 14)[-1] if cfg.get("max_atr_pct") is not None else None
    needs_trend_value = cfg.get("max_ema_distance_pct") is not None or cfg.get("min_trend_slope_pct") is not None
    trend_value = ema(closes, 50) if needs_trend_value else None
    prior_trend_value = ema(closes[:-12], 50) if cfg.get("min_trend_slope_pct") is not None and len(closes) >= 62 else None
    if not entry_quality_pass(candles, i, cfg, atr_value, trend_value, prior_trend_value):
        return False
    if cfg["kind"] == "breakout_retest":
        return breakout_retest_signal(candles, i, cfg)
    if cfg["kind"] == "mean_reversion":
        bands = bollinger_lower_series(closes, cfg["band_period"], cfg["band_std"])
        return (i > 0 and bands[i - 1] is not None and bands[i] is not None
                and candles[i - 1]["c"] <= bands[i - 1]
                and candles[i]["c"] > bands[i]
                and candles[i]["c"] > candles[i]["o"])
    if cfg["kind"] in ("ema", "pullback", "momentum"):
        fast, slow = ema(closes, cfg["fast"]), ema(closes, cfg["slow"])
        prev_fast, prev_slow = ema(closes[:-1], cfg["fast"]), ema(closes[:-1], cfg["slow"])
        if None in (fast, slow, prev_fast, prev_slow):
            return False
        if cfg["kind"] == "ema":
            return prev_fast <= prev_slow and fast > slow
        if fast <= slow:
            return False
        if cfg["kind"] == "pullback":
            return closes[-2] <= prev_fast and closes[-1] > fast
        prior_high = max(x["h"] for x in candles[i - cfg["window"]:i])
        return closes[-1] > prior_high
    prior_high = max(x["h"] for x in candles[i - cfg["window"]:i])
    return closes[-1] > prior_high


SIGNAL_CACHE = {}

def ema_series(values, period):
    out = [None] * len(values)
    if len(values) < period:
        return out
    value = sum(values[:period]) / period
    out[period - 1] = value
    alpha = 2.0 / (period + 1)
    for i in range(period, len(values)):
        value = alpha * values[i] + (1 - alpha) * value
        out[i] = value
    return out

def rsi_series(values, period=14):
    out = [None] * len(values)
    if len(values) <= period:
        return out
    gains = [max(values[i] - values[i - 1], 0.0) for i in range(1, period + 1)]
    losses = [max(values[i - 1] - values[i], 0.0) for i in range(1, period + 1)]
    avg_g, avg_l = sum(gains) / period, sum(losses) / period
    def calc(g, loss):
        return 100.0 if loss == 0 else 100 - 100 / (1 + g / loss)
    out[period] = calc(avg_g, avg_l)
    for i in range(period + 1, len(values)):
        change = values[i] - values[i - 1]
        avg_g = (avg_g * (period - 1) + max(change, 0.0)) / period
        avg_l = (avg_l * (period - 1) + max(-change, 0.0)) / period
        out[i] = calc(avg_g, avg_l)
    return out

def build_signal_series(candles, cfg):
    closes = [x["c"] for x in candles]
    highs = [x["h"] for x in candles]
    strength = rsi_series(closes, 14)
    trend = ema_series(closes, 50) if cfg.get("trend") else None
    long_trend = ema_series(closes, 200) if cfg.get("long_trend") else None
    quality_atr = atr_series(candles, 14) if cfg.get("max_atr_pct") is not None else None
    adx = adx_series(candles, 14) if cfg.get("adx_min") is not None else None
    directional = directional_positive_series(candles, 14) if cfg.get("directional") else None
    if cfg["kind"] in ("ema", "pullback", "momentum"):
        fast, slow = ema_series(closes, cfg["fast"]), ema_series(closes, cfg["slow"])
    else:
        fast = slow = None
    bands = (bollinger_lower_series(closes, cfg["band_period"], cfg["band_std"])
             if cfg["kind"] == "mean_reversion" else None)
    signals = [False] * len(candles)
    for i in range(60, len(candles)):
        r = strength[i]
        if r is None or not cfg["rsi_low"] <= r <= cfg["rsi_high"]:
            continue
        if adx is not None and (adx[i] is None or adx[i] < cfg["adx_min"]):
            continue
        if directional is not None and directional[i] is not True:
            continue
        if trend is not None:
            if trend[i] is None or closes[i] <= trend[i]:
                continue
            if cfg.get("rising_trend") and (i < 12 or trend[i - 12] is None or trend[i] <= trend[i - 12]):
                continue
        if long_trend is not None:
            if i < 224 or long_trend[i] is None or long_trend[i - 24] is None:
                continue
            if closes[i] <= long_trend[i] or long_trend[i] <= long_trend[i - 24]:
                continue
        prior_trend_value = trend[i - 12] if trend is not None and i >= 12 else None
        if not entry_quality_pass(candles, i, cfg,
                                  quality_atr[i] if quality_atr is not None else None,
                                  trend[i] if trend is not None else None,
                                  prior_trend_value):
            continue
        if cfg["kind"] == "mean_reversion":
            signals[i] = (i > 0 and bands[i - 1] is not None and bands[i] is not None
                          and closes[i - 1] <= bands[i - 1]
                          and closes[i] > bands[i] and candles[i]["c"] > candles[i]["o"])
        elif cfg["kind"] == "ema":
            if fast[i] is not None and slow[i] is not None and fast[i - 1] is not None and slow[i - 1] is not None:
                signals[i] = fast[i - 1] <= slow[i - 1] and fast[i] > slow[i]
        elif cfg["kind"] == "pullback":
            if fast[i] is not None and slow[i] is not None and fast[i - 1] is not None and slow[i - 1] is not None:
                signals[i] = fast[i] > slow[i] and closes[i - 1] <= fast[i - 1] and closes[i] > fast[i]
        elif cfg["kind"] == "momentum":
            window = cfg["window"]
            signals[i] = fast[i] is not None and slow[i] is not None and fast[i] > slow[i] and closes[i] > max(highs[i - window:i])
        elif cfg["kind"] == "breakout_retest":
            signals[i] = breakout_retest_signal(candles, i, cfg)
        else:
            window = cfg["window"]
            signals[i] = closes[i] > max(highs[i - window:i])
    return signals

def get_signal_series(candles, cfg):
    key = (id(candles), cfg["name"])
    if key not in SIGNAL_CACHE:
        SIGNAL_CACHE[key] = build_signal_series(candles, cfg)
    return SIGNAL_CACHE[key]

def update_position_drawdown(peak, max_dd, equity, qty, entry_fill, bar, fee, slippage,
                              is_exit=False, exit_reason=None, exit_raw=None):
    """Update conservative liquidation-value drawdown without marking after an exit."""
    if is_exit:
        exit_fill = exit_raw * (1 - slippage) * (1 - fee)
        exit_equity = equity + qty * (exit_fill - entry_fill)
        if exit_reason == "STOP":
            # Once stopped, do not use the candle's later/extreme low to mark a closed position.
            adverse_equity = exit_equity
        else:
            # For TARGET/TIME_EXIT, OHLC cannot reveal intrabar order; use the low conservatively.
            low_liquidation = bar["l"] * (1 - slippage) * (1 - fee)
            adverse_equity = equity + qty * (low_liquidation - entry_fill)
        if peak > 0:
            max_dd = max(max_dd, (peak - adverse_equity) / peak * 100)
        return max(peak, exit_equity), max_dd

    low_liquidation = bar["l"] * (1 - slippage) * (1 - fee)
    close_liquidation = bar["c"] * (1 - slippage) * (1 - fee)
    low_equity = equity + qty * (low_liquidation - entry_fill)
    close_equity = equity + qty * (close_liquidation - entry_fill)
    if peak > 0:
        max_dd = max(max_dd, (peak - low_equity) / peak * 100)
    return max(peak, close_equity), max_dd


VALID_SIGNAL_KINDS = {"ema", "pullback", "momentum", "donchian", "breakout_retest", "mean_reversion"}


def validate_candidate_configs():
    """Fail fast on malformed strategy definitions instead of silently treating them as Donchian."""
    names = set()
    for cfg in CANDIDATES:
        name = cfg.get("name")
        kind = cfg.get("kind")
        if not name or name in names:
            raise AssertionError(f"Missing or duplicate candidate name: {name!r}")
        names.add(name)
        if kind not in VALID_SIGNAL_KINDS:
            raise AssertionError(f"Unsupported candidate kind for {name}: {kind!r}")
        if not (0 <= cfg.get("rsi_low", -1) <= cfg.get("rsi_high", -1) <= 100):
            raise AssertionError(f"Invalid RSI bounds for {name}")
        if kind in {"momentum", "donchian", "breakout_retest"} and cfg.get("window", 0) < 2:
            raise AssertionError(f"Missing/invalid breakout window for {name}")
        if kind == "breakout_retest":
            if cfg.get("breakout_window", 0) < 1 or not (0 < cfg.get("retest_tolerance", -1) <= 0.02):
                raise AssertionError(f"Invalid breakout-retest parameters for {name}")
        if kind == "mean_reversion":
            if cfg.get("band_period", 0) < 10 or not (0.5 <= cfg.get("band_std", 0) <= 4):
                raise AssertionError(f"Invalid Bollinger parameters for {name}")
            if cfg.get("exit_above_ema", 0) < 2:
                raise AssertionError(f"Missing mean-reversion exit for {name}")
        if cfg.get("stop_loss") is not None and not (0 < cfg["stop_loss"] < 0.25):
            raise AssertionError(f"Invalid stop loss for {name}")
        if cfg.get("take_profit") is not None and cfg.get("take_profit", 0) <= 0:
            raise AssertionError(f"Invalid take profit for {name}")
    return len(names)


def run_self_tests():
    validated_candidates = validate_candidate_configs()
    if validated_candidates != len(CANDIDATES):
        raise AssertionError('Candidate configuration validation failed')
    # History payload validation: accept real complete candles, reject malformed data.
    valid_history = {"s": "ok", "t": [0], "o": [10], "h": [12], "l": [9], "c": [11]}
    if len(parse_history_response(valid_history, RAW_BAR_SECONDS * 2)) != 1:
        raise AssertionError("Valid Wallex history payload was rejected")
    if parse_history_response({"s": "no_data"}, RAW_BAR_SECONDS * 2) != []:
        raise AssertionError("Wallex no_data response should produce an empty page")
    malformed_history = {"s": "ok", "t": [0, RAW_BAR_SECONDS], "o": [10], "h": [12], "l": [9], "c": [11]}
    try:
        parse_history_response(malformed_history, RAW_BAR_SECONDS * 3)
    except RuntimeError:
        pass
    else:
        raise AssertionError("Mismatched OHLC arrays were accepted")
    invalid_history = {"s": "ok", "t": [0], "o": [10], "h": [8], "l": [9], "c": [11]}
    try:
        parse_history_response(invalid_history, RAW_BAR_SECONDS * 2)
    except RuntimeError:
        pass
    else:
        raise AssertionError("Invalid OHLC range was accepted")

    # Deterministic equivalence test: optimized cached signals must match the reference logic.
    candles = []
    for i in range(240):
        close = 100.0 + i * 0.05 + 3.0 * math.sin(i / 8.0) + 0.8 * math.sin(i / 2.0)
        candles.append({"t": i * 3600, "o": close, "h": close * 1.002,
                        "l": close * 0.998, "c": close})
    for cfg in CANDIDATES:
        cached = build_signal_series(candles, cfg)
        for i in range(60, len(candles)):
            if cached[i] != bool(make_signal(candles, i, cfg)):
                raise AssertionError(f"Signal cache mismatch: {cfg['name']} at index {i}")

    # Deterministic breakout-retest signal test.
    retest_bars = [{"t": k*3600, "o":100.0, "h":100.2, "l":99.8, "c":100.0} for k in range(80)]
    retest_cfg = {"window":20, "breakout_window":5, "retest_tolerance":0.003}
    retest_bars[76].update({"o":100.3,"h":101.0,"l":100.2,"c":100.8})
    retest_bars[79].update({"o":100.1,"h":100.7,"l":100.15,"c":100.5})
    if not breakout_retest_signal(retest_bars,79,retest_cfg):
        raise AssertionError("Breakout-retest reclaim test failed")
    retest_bars[79].update({"o":100.6,"h":100.7,"l":100.15,"c":100.5})
    if breakout_retest_signal(retest_bars,79,retest_cfg):
        raise AssertionError("Weak reclaim must not trigger breakout-retest entry")

    atr_test = atr_series(candles, 14)
    if atr_test[14] is None or atr_test[14] <= 0 or atr_test[100] is None:
        raise AssertionError("ATR series failed to initialize")

    # A stop exit must not count a later extreme candle low after the position is closed.
    peak, dd = update_position_drawdown(
        100_000.0, 0.0, 100_000.0, 1000.0, 100.0,
        {"o": 100.0, "h": 105.0, "l": 80.0, "c": 102.0},
        0.0, 0.0, True, "STOP", 98.0
    )
    expected_exit_equity = 98_000.0
    expected_dd = (100_000.0 - expected_exit_equity) / 100_000.0 * 100
    if abs(dd - expected_dd) > 1e-9:
        raise AssertionError("Stop-exit drawdown incorrectly used post-exit candle low")

    # An open position must register the intrabar low against the prior peak before a new close peak.
    _, dd = update_position_drawdown(
        100_000.0, 0.0, 100_000.0, 1000.0, 100.0,
        {"o": 100.0, "h": 112.0, "l": 90.0, "c": 110.0},
        0.0, 0.0
    )
    if abs(dd - 10.0) > 1e-9:
        raise AssertionError("Intrabar drawdown ordering test failed")

    # Simulator fixtures: one signal at bar 60 must enter at the next bar's open.
    cfg = {"name": "SELF_TEST", "kind": "ema", "fast": 8, "slow": 21,
           "rsi_low": 0, "rsi_high": 100, "trend": False}
    def fixture():
        return [{"t": i * 3600, "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0}
                for i in range(100)]
    test_signals = [False] * 100
    test_signals[60] = True
    fee, slip = 0.003, 0.002

    # Target execution and exact round-trip fee/slippage accounting.
    bars = fixture()
    bars[61].update({"h": 105.0, "l": 99.0, "c": 103.0})
    result = simulate(bars, 60, 90, cfg, fee, slip, test_signals)
    if result["trades"] != 1 or result["trade_log"][0]["reason"] != "TARGET":
        raise AssertionError("Target exit test failed")
    if result["trade_log"][0]["entry_time"] != bars[61]["t"]:
        raise AssertionError("Lookahead/entry timing test failed")
    entry_fill = 100.0 * (1 + slip) * (1 + fee)
    exit_fill = 104.0 * (1 - slip) * (1 - fee)
    expected_qty = min(START_EQUITY * RISK_FRACTION /
                       (entry_fill - 98.0 * (1 - slip) * (1 - fee)),
                       START_EQUITY * MAX_POSITION_EQUITY_FRACTION / entry_fill)
    expected_pnl = expected_qty * (exit_fill - entry_fill)
    if abs(result["trade_log"][0]["pnl"] - expected_pnl) > 1e-8:
        raise AssertionError("Round-trip fee/slippage accounting test failed")

    # Cost-aware break-even activates from the previous completed candle and exits without net loss.
    bars = fixture()
    bars[62].update({"h": 103.0, "l": 100.5, "c": 102.5})
    bars[63].update({"o": 102.0, "h": 103.0, "l": 99.5, "c": 101.0})
    be_cfg = {**cfg, "stop_loss": 0.02, "take_profit": None,
              "break_even_r": 0.75, "max_hold_bars": 20}
    result = simulate(bars, 60, 90, be_cfg, 0.0, 0.0, test_signals)
    if result["trade_log"][0]["reason"] != "BREAKEVEN_STOP":
        raise AssertionError(f"Break-even stop activation test failed: {result['trade_log'][0]}")
    if abs(result["trade_log"][0]["pnl"]) > 1e-8:
        raise AssertionError("Break-even stop should not lose money before costs")

    # Reject a breakout entry when the next-bar open gaps too far above signal close.
    bars = fixture()
    bars[61]["o"] = 102.0
    gap_cfg = {**cfg, "max_entry_gap_pct": 0.01}
    result = simulate(bars, 60, 90, gap_cfg, 0.0, 0.0, test_signals)
    if result["trades"] != 0:
        raise AssertionError("Maximum entry-gap filter failed to reject a chased entry")

    # If stop and target are both touched in one candle, conservative stop-first wins.
    bars = fixture()
    bars[61].update({"h": 105.0, "l": 97.0, "c": 101.0})
    result = simulate(bars, 60, 90, cfg, 0.0, 0.0, test_signals)
    if result["trade_log"][0]["reason"] != "STOP":
        raise AssertionError("Stop-first same-candle test failed")

    # A gap below stop must fill at the opening price, not the stop trigger.
    bars = fixture()
    # Enter normally at bar 61 open=100, then gap below the 98 stop at bar 62.
    bars[62].update({"o": 95.0, "h": 96.0, "l": 94.0, "c": 95.0})
    result = simulate(bars, 60, 90, cfg, 0.0, 0.0, test_signals)
    gap_entry_fill = 100.0 * (1 + 0.0) * (1 + 0.0)
    gap_stop = 100.0 * (1 - STOP_LOSS)
    gap_per_unit_risk = max(gap_entry_fill - gap_stop, gap_entry_fill * 0.0001)
    gap_qty = min(START_EQUITY * RISK_FRACTION / gap_per_unit_risk,
                  START_EQUITY / gap_entry_fill)
    if result["trade_log"][0]["reason"] != "STOP":
        raise AssertionError(f"Gap-stop reason failed: {result['trade_log'][0]}")
    gap_expected_pnl = gap_qty * (95.0 - gap_entry_fill)
    if abs(result["trade_log"][0]["pnl"] - gap_expected_pnl) > 1e-8:
        raise AssertionError(
            f"Gap-stop fill failed: actual={result['trade_log'][0]['pnl']}, "
            f"expected={gap_expected_pnl}, qty={gap_qty}"
        )

    # Trailing stop is armed by a completed candle and evaluated from the next candle.
    bars = fixture()
    bars[62].update({"h": 104.0, "l": 102.0, "c": 103.0})
    bars[63].update({"o": 103.0, "h": 105.0, "l": 101.0, "c": 102.0})
    trail_cfg = {"name": "TRAIL_TEST", "kind": "ema", "fast": 8, "slow": 21,
                 "rsi_low": 0, "rsi_high": 100, "trend": False,
                 "stop_loss": 0.03, "take_profit": None,
                 "trailing_activation": 0.02, "trailing_distance": 0.025,
                 "max_hold_bars": 20}
    result = simulate(bars, 60, 90, trail_cfg, 0.0, 0.0, test_signals)
    expected_trail = 104.0 * (1 - 0.025)
    expected_trail_qty = (START_EQUITY * RISK_FRACTION) / (100.0 - 97.0)
    if result["trade_log"][0]["reason"] != "TRAIL_STOP":
        raise AssertionError(f"Trailing-stop reason failed: {result['trade_log'][0]}")
    if abs(result["trade_log"][0]["pnl"] - (expected_trail - 100.0) * expected_trail_qty) > 1e-8:
        raise AssertionError("Trailing-stop fill or risk-based sizing failed")

    # With no stop/target touch, the trade exits at the final available close.
    bars = fixture()
    bars[97]["c"] = 102.0
    result = simulate(bars, 60, 90, cfg, 0.0, 0.0, test_signals)
    if result["trade_log"][0]["reason"] != "TIME_EXIT" or result["trade_log"][0]["exit_time"] != bars[89]["t"]:
        raise AssertionError("Time-exit boundary test failed")
    print("SELF-TESTS: PASS (signal parity, next-bar entry, target, stop-first, gap-stop, time-exit, costs, drawdown)", flush=True)


def simulate(candles, start, end, cfg, fee, slippage, signals_override=None):
    equity = START_EQUITY
    peak = equity
    max_dd = 0.0
    trades = []
    i = max(start, 60)
    signals = signals_override if signals_override is not None else get_signal_series(candles, cfg)
    atr_values = atr_series(candles, 14) if any(k in cfg for k in ("atr_stop_multiple", "atr_target_multiple", "atr_trailing_multiple")) else None
    exit_ema_period = cfg.get("exit_below_ema") or cfg.get("exit_above_ema")
    exit_ema = ema_series([x["c"] for x in candles], exit_ema_period) if exit_ema_period else None
    if len(signals) != len(candles):
        raise ValueError("signals_override length must match candles")
    while i < end - 1:
        if not signals[i]:
            i += 1
            continue
        entry_bar = i + 1
        entry_raw = candles[entry_bar]["o"]
        max_entry_gap = cfg.get("max_entry_gap_pct")
        if max_entry_gap is not None:
            signal_close = candles[i]["c"]
            if signal_close <= 0 or entry_raw > signal_close * (1 + max_entry_gap):
                i += 1
                continue
        entry_fill = entry_raw * (1 + slippage) * (1 + fee)
        stop_pct = cfg.get("stop_loss", STOP_LOSS)
        target_pct = cfg.get("take_profit", TAKE_PROFIT)
        max_hold_bars = cfg.get("max_hold_bars", MAX_HOLD_BARS)
        entry_atr = atr_values[i] if atr_values is not None else None
        if atr_values is not None and (entry_atr is None or entry_atr <= 0):
            i += 1
            continue
        stop = (entry_raw - entry_atr * cfg["atr_stop_multiple"]
                if cfg.get("atr_stop_multiple") is not None else entry_raw * (1 - stop_pct))
        target = (entry_raw + entry_atr * cfg["atr_target_multiple"]
                  if cfg.get("atr_target_multiple") is not None else
                  entry_raw * (1 + target_pct) if target_pct is not None else None)
        trailing_activation = cfg.get("trailing_activation")
        trailing_distance = cfg.get("trailing_distance")
        highest_high = entry_raw
        risk_cash = equity * MAX_RISK_PER_TRADE_FRACTION
        per_unit_risk = max(entry_fill - stop * (1 - slippage) * (1 - fee), entry_fill * 0.0001)
        qty = min(risk_cash / per_unit_risk, equity * MAX_POSITION_EQUITY_FRACTION / entry_fill)
        last_bar = min(end - 1, entry_bar + max_hold_bars)
        exit_bar, exit_raw, reason = last_bar, candles[last_bar]["c"], "TIME_EXIT"
        for j in range(entry_bar, last_bar + 1):
            bar = candles[j]
            # Apply the trail from the prior completed candle only; OHLC cannot reveal
            # whether the current candle made its high before or after its low.
            active_stop = stop
            if (trailing_activation is not None and trailing_distance is not None
                    and highest_high >= entry_raw * (1 + trailing_activation)):
                active_stop = max(stop, highest_high * (1 - trailing_distance))
            trail_active = False
            if trailing_activation is not None and trailing_distance is not None and highest_high >= entry_raw * (1 + trailing_activation):
                trail_active = True
            if cfg.get("atr_trailing_multiple") is not None and entry_atr is not None:
                trail_active = True
                active_stop = max(active_stop, highest_high - entry_atr * cfg["atr_trailing_multiple"])
            # Cost-aware break-even: modeled round-trip fees and slippage are covered.
            # Activation uses the previous completed candle only (no intrabar look-ahead).
            break_even_r = cfg.get("break_even_r")
            initial_risk = max(entry_raw - stop, entry_raw * 0.0001)
            break_even_level = entry_fill / ((1 - slippage) * (1 - fee))
            if break_even_r is not None and highest_high >= entry_raw + initial_risk * break_even_r:
                active_stop = max(active_stop, break_even_level)
            if bar["l"] <= active_stop:
                exit_reason = ("TRAIL_STOP" if trail_active else
                               "BREAKEVEN_STOP" if break_even_r is not None and active_stop >= break_even_level else
                               "STOP")
                exit_bar, exit_raw, reason = j, min(active_stop, bar["o"]), exit_reason
                break
            if target is not None and bar["h"] >= target:
                exit_bar, exit_raw, reason = j, target, "TARGET"
                break
            if exit_ema is not None and exit_ema[j] is not None:
                if cfg.get("exit_above_ema") and bar["c"] > exit_ema[j]:
                    exit_bar, exit_raw, reason = j, bar["c"], "MEAN_REVERSION_EXIT"
                    break
                if cfg.get("exit_below_ema") and bar["c"] < exit_ema[j]:
                    exit_bar, exit_raw, reason = j, bar["c"], "TREND_EXIT"
                    break
            highest_high = max(highest_high, bar["h"])

        # Mark only while the position is open. The exit candle is handled separately
        # so a stop-out is not charged for a low that may have occurred after the exit.
        for j in range(entry_bar, exit_bar):
            peak, max_dd = update_position_drawdown(
                peak, max_dd, equity, qty, entry_fill, candles[j], fee, slippage
            )
        peak, max_dd = update_position_drawdown(
            peak, max_dd, equity, qty, entry_fill, candles[exit_bar], fee, slippage,
            is_exit=True, exit_reason=reason, exit_raw=exit_raw
        )

        exit_fill = exit_raw * (1 - slippage) * (1 - fee)
        pnl = qty * (exit_fill - entry_fill)
        equity += pnl
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak * 100 if peak > 0 else 0.0)
        trades.append({"entry_time": candles[entry_bar]["t"], "exit_time": candles[exit_bar]["t"], "pnl": pnl, "reason": reason})
        i = exit_bar + 1
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] < 0]
    return {"trades": len(trades), "wins": len(wins), "net_pnl": sum(t["pnl"] for t in trades),
            "return_pct": (equity / START_EQUITY - 1) * 100,
            "gross_profit": sum(t["pnl"] for t in wins),
            "gross_loss": abs(sum(t["pnl"] for t in losses)),
            "max_drawdown_pct": max_dd, "trade_log": trades}


def benchmark(candles, start, end, fee, slippage):
    if end <= start + 1:
        return 0.0
    buy = candles[start + 1]["o"] * (1 + slippage) * (1 + fee)
    sell = candles[end - 1]["c"] * (1 - slippage) * (1 - fee)
    return (sell / buy - 1) * BENCHMARK_EXPOSURE * 100


def median(values):
    values = sorted(values)
    if not values:
        return 0.0
    mid = len(values) // 2
    if len(values) % 2:
        return values[mid]
    return (values[mid - 1] + values[mid]) / 2


def summarize(rows):
    all_trades = [t for row in rows for t in row["result"]["trade_log"]]
    wins = sum(t["pnl"] > 0 for t in all_trades)
    gp = sum(t["pnl"] for t in all_trades if t["pnl"] > 0)
    gl = abs(sum(t["pnl"] for t in all_trades if t["pnl"] < 0))
    returns = [r["result"]["return_pct"] for r in rows]
    benchmarks = [r["benchmark_pct"] for r in rows]
    dds = [r["result"]["max_drawdown_pct"] for r in rows]
    return {
        "markets_tested": len(rows),
        "oos_trades": len(all_trades),
        "oos_win_rate_pct": round(wins / len(all_trades) * 100, 2) if all_trades else 0,
        "pooled_profit_factor": round(gp / gl, 3) if gl else None,
        "gross_profit_tmn": round(gp, 2),
        "gross_loss_tmn": round(gl, 2),
        "profitable_markets": sum(x > 0 for x in returns),
        "average_oos_market_return_pct": round(sum(returns) / len(returns), 3) if returns else 0,
        "median_oos_market_return_pct": round(median(returns), 3),
        "average_fixed_exposure_buy_hold_pct": round(sum(benchmarks) / len(benchmarks), 3) if benchmarks else 0,
        "excess_vs_fixed_exposure_buy_hold_pct": round(sum(returns) / len(returns) - sum(benchmarks) / len(benchmarks), 3) if returns else 0,
        "average_oos_max_drawdown_pct": round(sum(dds) / len(dds), 3) if dds else 0
    }


def trade_diagnostics(rows, candles_by_symbol):
    trades = [t for row in rows for t in row["oos"]["trade_log"]]
    reasons = {}
    entry_regimes = {"BULL": [], "BEAR": [], "SIDEWAYS": [], "UNKNOWN": []}
    for row in rows:
        candles = candles_by_symbol[row["symbol"]]
        times = [bar["t"] for bar in candles]
        for trade in row["oos"]["trade_log"]:
            item = reasons.setdefault(trade["reason"], {"count": 0, "net_pnl_tmn": 0.0})
            item["count"] += 1
            item["net_pnl_tmn"] += trade["pnl"]
            # Classify using only the 30 days ending immediately before entry.
            import bisect
            entry_idx = bisect.bisect_left(times, trade["entry_time"])
            prior_idx = entry_idx - 6 * 30
            if prior_idx >= 0 and entry_idx < len(candles):
                prior_price = candles[prior_idx]["c"]
                entry_price = candles[entry_idx]["o"]
                move = (entry_price / prior_price - 1) * 100 if prior_price > 0 else None
                regime = "BULL" if move is not None and move >= 5 else "BEAR" if move is not None and move <= -5 else "SIDEWAYS"
            else:
                regime = "UNKNOWN"
            entry_regimes[regime].append(trade)
    for item in reasons.values():
        item["net_pnl_tmn"] = round(item["net_pnl_tmn"], 2)
    regime_summary = {}
    for regime, group in entry_regimes.items():
        gp = sum(t["pnl"] for t in group if t["pnl"] > 0)
        gl = abs(sum(t["pnl"] for t in group if t["pnl"] < 0))
        regime_summary[regime] = {
            "trades": len(group),
            "win_rate_pct": round(sum(t["pnl"] > 0 for t in group) / len(group) * 100, 2) if group else 0.0,
            "profit_factor": round(gp / gl, 3) if gl else None,
            "net_pnl_tmn": round(sum(t["pnl"] for t in group), 2),
            "average_pnl_tmn": round(sum(t["pnl"] for t in group) / len(group), 2) if group else 0.0
        }
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [t["pnl"] for t in trades if t["pnl"] < 0]
    holding_hours = [(t["exit_time"] - t["entry_time"]) / 3600 for t in trades]
    return {
        "exit_reasons": reasons,
        "entry_regime_diagnostics_lookback_30d": regime_summary,
        "average_win_tmn": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "average_loss_tmn": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "average_holding_hours": round(sum(holding_hours) / len(holding_hours), 2) if holding_hours else 0.0,
        "market_results": [
            {
                "symbol": row["symbol"],
                "return_pct": round(row["oos"]["return_pct"], 3),
                "max_drawdown_pct": round(row["oos"]["max_drawdown_pct"], 3),
                "trades": row["oos"]["trades"],
                "net_pnl_tmn": round(row["oos"]["net_pnl"], 2)
            }
            for row in rows
        ]
    }

def regime_name(price_return_pct):
    # Ex-post descriptive label for a completed window, not a predictive signal.
    if price_return_pct >= 5:
        return "BULL"
    if price_return_pct <= -5:
        return "BEAR"
    return "SIDEWAYS"


def main():
    run_self_tests()
    print("=" * 64)
    print("WALLEX AUTO TRADER V29 - FOUR HOUR")
    print("730-DAY 4H WALK-FORWARD / MULTI-WINDOW / COST ROBUSTNESS RESEARCH ONLY")
    print("=" * 64)
    try:
        raw = fetch_markets()
    except Exception as exc:
        failure = {
            "version": 29,
            "generated_utc": datetime.now(timezone.utc).isoformat(),
            "status": "DATA_UNAVAILABLE",
            "stage": "public_market_metadata",
            "error": str(exc)[:1000],
            "lookback_days_requested": LOOKBACK_DAYS,
            "real_trading": False,
            "paper_orders": False,
            "withdrawals": False,
            "risk_lock": True,
            "note": "No cached or fabricated market data was used; no qualification or execution was attempted."
        }
        Path("auto_trader_v29_fetch_failure.json").write_text(
            json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("V29 DATA FAILURE REPORT SAVED")
        raise
    markets = select_markets(raw)
    if not markets:
        raise RuntimeError("No liquid TMN markets selected")
    print("EXCHANGE MARKETS:", len(raw))
    print("LIQUID MARKETS SELECTED:", len(markets))
    print("LOOKBACK DAYS:", LOOKBACK_DAYS)
    print("TRAIN / FINAL OOS:", int(TRAIN_FRACTION * 100), "/", int((1 - TRAIN_FRACTION) * 100))
    print("CANDIDATE FAMILIES: TREND PULLBACK / MOMENTUM BREAKOUT / DONCHIAN / BOLLINGER MEAN REVERSION")
    print("CANDIDATES:", len(CANDIDATES))
    print("ENTRY EXPERIMENTS: confirmed breakout-retest and reclaim after prior resistance break")
    print("EXPERIMENTAL VARIANTS: directional +DI confirmation with ADX/EMA200/RSI filters")
    print("COST SCENARIOS:", len(COST_SCENARIOS))
    print("RISK MODEL: 0.5% equity risk / 25% max notional per trade")
    status_counts = {}
    valid = []
    rejected_markets = {}
    history_quality = {}
    for idx, symbol in enumerate(markets, 1):
        status, candles, error = fetch_ohlc(symbol)
        status_counts[status] = status_counts.get(status, 0) + 1
        if status != "OK":
            reason = f"API_FETCH_ERROR: {status}; {error}; candles={len(candles)}"
            rejected_markets[symbol] = reason
            print(f"SKIP {symbol}: {reason}")
        else:
            span_seconds = candles[-1]["t"] - candles[0]["t"] if len(candles) > 1 else 0
            coverage_days = span_seconds / 86400
            expected_bars = max(1, int(span_seconds // BAR_SECONDS) + 1)
            density = len(candles) / expected_bars
            max_gap_hours = max(
                ((candles[i]["t"] - candles[i - 1]["t"]) / 3600 for i in range(1, len(candles))),
                default=0.0
            )
            latest_candle_age_hours = max(
                0.0, (int(time.time()) - (candles[-1]["t"] + BAR_SECONDS)) / 3600
            )
            quality = {
                "candles": len(candles),
                "coverage_days": round(coverage_days, 2),
                "bar_density_pct": round(density * 100, 2),
                "max_gap_hours": round(max_gap_hours, 2),
                "latest_candle_age_hours": round(latest_candle_age_hours, 2)
            }
            history_quality[symbol] = quality
            failures = []
            if len(candles) < MIN_CANDLES:
                failures.append(f"candles<{MIN_CANDLES}")
            if coverage_days < MIN_COVERAGE_DAYS:
                failures.append(f"coverage<{MIN_COVERAGE_DAYS}d")
            if density < MIN_CANDLE_DENSITY:
                failures.append(f"density<{MIN_CANDLE_DENSITY:.0%}")
            if max_gap_hours > MAX_GAP_HOURS:
                failures.append(f"gap>{MAX_GAP_HOURS}h")
            if latest_candle_age_hours > MAX_LATEST_CANDLE_AGE_HOURS:
                failures.append(f"latest_candle_age>{MAX_LATEST_CANDLE_AGE_HOURS}h")
            if failures:
                reason = "INSUFFICIENT_HISTORY: " + ", ".join(failures)
                rejected_markets[symbol] = reason
                print(f"SKIP {symbol}: {reason}; quality={json.dumps(quality, sort_keys=True)}")
            else:
                valid.append((symbol, candles))
                print("HISTORY", symbol, "quality=", json.dumps(quality, sort_keys=True))
        if idx < len(markets):
            time.sleep(PAUSE)

    print("HISTORY STATUS:", json.dumps(status_counts, sort_keys=True))
    print("VALID MARKETS:", len(valid), "/", len(markets))
    print("REJECTED MARKETS:", json.dumps(rejected_markets, sort_keys=True))
    if not valid:
        raise RuntimeError("No markets met the 730-day history and data-quality requirements")

    # Persist the exact validated candle set for the synchronized shared-cash
    # portfolio pass later in this same workflow. This file is an artifact only.
    cache_payload = {
        "version": 1,
        "source_report_version": 29,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "symbols": {symbol: candles for symbol, candles in valid}
    }
    Path("auto_trader_v29_candles.json").write_text(
        json.dumps(cache_payload, separators=(",", ":")), encoding="utf-8"
    )
    print("VALIDATED CANDLE CACHE SAVED:", len(valid), "markets")

    split_by_symbol = {symbol: int(len(candles) * TRAIN_FRACTION) for symbol, candles in valid}
    base_results = {cfg["name"]: [] for cfg in CANDIDATES}
    regime_rows = {cfg["name"]: {"BULL": [], "BEAR": [], "SIDEWAYS": []} for cfg in CANDIDATES}

    for cfg in CANDIDATES:
        for symbol, candles in valid:
            split = split_by_symbol[symbol]
            train = simulate(candles, 60, split, cfg, BASE_FEE, BASE_SLIPPAGE)
            oos = simulate(candles, split, len(candles), cfg, BASE_FEE, BASE_SLIPPAGE)
            base_results[cfg["name"]].append({
                "symbol": symbol,
                "train_return_pct": train["return_pct"],
                "oos": oos,
                "benchmark_pct": benchmark(candles, split, len(candles), BASE_FEE, BASE_SLIPPAGE)
            })

            # Divide the untouched OOS interval into consecutive ~30-day windows.
            # Regime labels are descriptive classifications using each completed window.
            window = 6 * 30
            for start in range(split, len(candles) - 60, window):
                end = min(len(candles), start + window)
                if end - start < 48:
                    continue
                market_move = (candles[end - 1]["c"] / candles[start + 1]["o"] - 1) * 100
                regime = regime_name(market_move)
                rr = simulate(candles, start, end, cfg, BASE_FEE, BASE_SLIPPAGE)
                regime_rows[cfg["name"]][regime].append({
                    "symbol": symbol, "return_pct": rr["return_pct"],
                    "trades": rr["trades"], "benchmark_pct": benchmark(candles, start, end, BASE_FEE, BASE_SLIPPAGE)
                })

    summaries = {}
    for cfg in CANDIDATES:
        name = cfg["name"]
        rows = base_results[name]
        summaries[name] = summarize([{"result": x["oos"], "benchmark_pct": x["benchmark_pct"]} for x in rows])
        summaries[name]["average_train_market_return_pct"] = round(sum(x["train_return_pct"] for x in rows) / len(rows), 3)
        summaries[name]["regime_windows"] = {}
        for regime, entries in regime_rows[name].items():
            summaries[name]["regime_windows"][regime] = {
                "windows": len(entries),
                "average_strategy_return_pct": round(sum(x["return_pct"] for x in entries) / len(entries), 3) if entries else None,
                "average_buy_hold_pct": round(sum(x["benchmark_pct"] for x in entries) / len(entries), 3) if entries else None,
                "total_trades": sum(x["trades"] for x in entries)
            }
        print("BASE COST CANDIDATE", name, json.dumps(summaries[name], sort_keys=True))

    cost_sensitivity = {}
    for scenario in COST_SCENARIOS:
        cost_sensitivity[scenario["name"]] = {}
        for cfg in CANDIDATES:
            name = cfg["name"]
            rows = []
            for symbol, candles in valid:
                split = split_by_symbol[symbol]
                result = simulate(candles, split, len(candles), cfg, scenario["fee"], scenario["slippage"])
                rows.append({"result": result, "benchmark_pct": benchmark(candles, split, len(candles), scenario["fee"], scenario["slippage"])})
            cost_sensitivity[scenario["name"]][name] = summarize(rows)
            print("COST", scenario["name"], name, json.dumps(cost_sensitivity[scenario["name"]][name], sort_keys=True))

    # V29: repeat untouched OOS evaluation from three chronological cut points.
    # This tests whether apparent performance depends on one arbitrary 70/30 split.
    fold_splits = [0.50, 0.60, 0.70]
    fold_robustness = {}
    for cfg in CANDIDATES:
        name = cfg["name"]
        fold_rows = []
        fold_details = []
        for fraction in fold_splits:
            rows = []
            for symbol, candles in valid:
                split = int(len(candles) * fraction)
                result = simulate(candles, split, len(candles), cfg, BASE_FEE, BASE_SLIPPAGE)
                rows.append({"result": result,
                             "benchmark_pct": benchmark(candles, split, len(candles), BASE_FEE, BASE_SLIPPAGE)})
            summary = summarize(rows)
            fold_details.append({"train_fraction": fraction, **summary})
            fold_rows.append(summary)
        positive_folds = sum(x["average_oos_market_return_pct"] > 0 for x in fold_rows)
        pf_folds = sum(x["pooled_profit_factor"] is not None and x["pooled_profit_factor"] > 1.0 for x in fold_rows)
        fold_robustness[name] = {
            "folds": fold_details,
            "positive_return_folds": positive_folds,
            "folds_with_profit_factor_above_1": pf_folds,
            "median_fold_return_pct": round(median([x["average_oos_market_return_pct"] for x in fold_rows]), 3),
            "minimum_fold_return_pct": round(min(x["average_oos_market_return_pct"] for x in fold_rows), 3),
            "stable_positive": positive_folds >= 2 and pf_folds >= 2
        }
        print("FOLD ROBUSTNESS", name, json.dumps(fold_robustness[name], sort_keys=True))

    qualification = {}
    for name, s in summaries.items():
        qualification[name] = bool(
            s["oos_trades"] >= 150
            and s["oos_win_rate_pct"] >= 45
            and s["pooled_profit_factor"] is not None
            and s["pooled_profit_factor"] >= 1.2
            and s["profitable_markets"] >= max(8, int(len(valid) * 0.50))
            and s["excess_vs_fixed_exposure_buy_hold_pct"] > 0
            and s["average_oos_max_drawdown_pct"] <= 8
            and s["average_train_market_return_pct"] > 0
            and cost_sensitivity["STRESS"][name]["pooled_profit_factor"] is not None
            and cost_sensitivity["STRESS"][name]["pooled_profit_factor"] >= 1.0
            and cost_sensitivity["STRESS"][name]["excess_vs_fixed_exposure_buy_hold_pct"] > 0
            and fold_robustness[name]["stable_positive"]
        )

    report = {
        "version": 29,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "lookback_days_requested": LOOKBACK_DAYS,
        "train_fraction": TRAIN_FRACTION,
        "markets_selected": len(markets),
        "valid_markets": len(valid),
        "history_status_counts": status_counts,
        "history_quality_thresholds": {
            "minimum_coverage_days": MIN_COVERAGE_DAYS,
            "minimum_candles": MIN_CANDLES,
            "minimum_bar_density_pct": MIN_CANDLE_DENSITY * 100,
            "maximum_gap_hours": MAX_GAP_HOURS,
            "maximum_latest_candle_age_hours": MAX_LATEST_CANDLE_AGE_HOURS
        },
        "history_quality": history_quality,
        "rejected_markets": rejected_markets,
        "actual_history_coverage_days": {
            symbol: round((candles[-1]["t"] - candles[0]["t"]) / 86400, 2)
            for symbol, candles in valid
        },
        "candidate_parameters": CANDIDATES,
        "cost_scenarios": COST_SCENARIOS,
        "risk_model": {"risk_per_trade_pct": MAX_RISK_PER_TRADE_FRACTION * 100, "max_position_equity_pct": MAX_POSITION_EQUITY_FRACTION * 100, "default_stop_loss_pct": STOP_LOSS * 100,
                       "default_take_profit_pct": TAKE_PROFIT * 100, "default_max_hold_bars": MAX_HOLD_BARS,
                       "candidate_specific_exits": True, "atr_scaled_exits": True, "trend_close_exit": True, "cost_aware_break_even": True},
        "benchmark": {"type": "BUY_AND_HOLD_FIXED_EXPOSURE", "fixed_exposure_pct": BENCHMARK_EXPOSURE * 100},
        "base_cost_summaries": summaries,
        "base_cost_trade_diagnostics": {
            name: trade_diagnostics(rows, dict(valid)) for name, rows in base_results.items()
        },
        "evaluation_scope": "Independent per-market simulations with equal starting equity; not a synchronized multi-market portfolio.",
        "cost_sensitivity": cost_sensitivity,
        "walk_forward_fold_robustness": {
            "train_fractions": fold_splits,
            "description": "Repeated chronological OOS evaluations from 50/50, 60/40, and 70/30 cut points; overlapping OOS windows are robustness checks, not independent samples.",
            "candidates": fold_robustness
        },
        "qualification": qualification,
        "entries_enabled": False,
        "paper_orders": False,
        "real_trading": False,
        "withdrawals": False,
        "risk_lock": True,
        "note": "V29 retains prior candidate families and adds pre-registered Bollinger lower-band reclaim mean-reversion candidates with bullish EMA200 regime filter and EMA20 recovery exit, alongside breakout-retest, entry-quality, ATR, and cost-aware break-even experiments. Candidate schemas are validated before research; unknown signal kinds fail fast rather than silently falling back to Donchian. Break-even activation uses only prior completed candle highs and adjusts the raw stop for modeled fees and slippage. Final 30 percent is chronological holdout. Parameters are fixed ex ante. Regime labels are retrospective descriptions of completed OOS windows, not predictive signals. Per-market simulations are not a combined live portfolio. Drawdown includes adverse intrabar low marks on open positions and estimated liquidation costs. The buy-and-hold comparator uses fixed 50% exposure and is not risk-matched to the strategy. Markets are excluded unless they meet minimum coverage, candle count, 4-hour bar density, and maximum-gap thresholds; actual quality and rejection reasons are reported."
    }
    tmp = REPORT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(REPORT_FILE)
    print("QUALIFICATION:", json.dumps(qualification, sort_keys=True))
    print("PAPER ORDERS: DISABLED")
    print("REAL TRADING: DISABLED")
    print("RISK LOCK: TRUE")
    print("V29 REPORT SAVED")


if __name__ == "__main__":
    main()
