import json
import time
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

# WALLEX AUTO TRADER V9
# Strategy research + walk-forward historical simulation ONLY.
# No private API, no order endpoint, no real or paper orders are submitted.
# Live entries remain disabled until a strategy passes validation.

MARKETS_URL = "https://api.wallex.ir/v1/markets"
HISTORY_URL = "https://api.wallex.ir/v1/udf/history"
STATE_FILE = Path("auto_trader_v9_state.json")
V8_STATE_FILE = Path("auto_trader_v8_state.json")

CANDLE_RESOLUTION = "60"
LOOKBACK_DAYS = 14
REQUEST_TIMEOUT = 20
REQUEST_PAUSE = 0.08
FEE_PER_SIDE = 0.003
SLIPPAGE_PER_SIDE = 0.002
MIN_QUOTE_VOLUME_TMN = 1_000_000_000
MAX_MARKETS_FOR_BACKTEST = 157
MAX_HOLD_BARS = 24
STOP_LOSS_PCT = 0.015
TAKE_PROFIT_PCT = 0.025
STRATEGIES = ("EMA_CROSS_RSI", "MOMENTUM_PULLBACK")
EXCLUDED = {"USDT", "USDC", "DAI", "EUR", "TRY"}
REAL_TRADING = False
PAPER_ORDERS = False


def utc_now():
    return datetime.now(timezone.utc)


def request_json(url, timeout=REQUEST_TIMEOUT):
    req = urllib.request.Request(
        url, headers={"User-Agent": "Wallex-AutoTrader-V9-Research",
                      "Accept": "application/json", "Connection": "close"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_markets():
    """Fetch public market data with bounded retries for transient Wallex failures."""
    request = urllib.request.Request(
        MARKETS_URL,
        headers={"User-Agent": "Wallex-AutoTrader-V9-Research",
                 "Accept": "application/json", "Connection": "close"},
        method="GET"
    )
    max_attempts = 3
    timeout_seconds = 30
    retryable_http_codes = {408, 425, 429, 500, 502, 503, 504}
    last_error = None

    for attempt in range(1, max_attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                data = json.loads(response.read().decode("utf-8"))
            if not data.get("success"):
                raise RuntimeError("Wallex market endpoint returned success=false")
            symbols = data.get("result", {}).get("symbols", {})
            if not isinstance(symbols, dict) or not symbols:
                raise RuntimeError("Empty market list")
            print(f"MARKET DATA FETCH OK on attempt {attempt}/{max_attempts}")
            return symbols
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in retryable_http_codes:
                raise RuntimeError(
                    f"Market endpoint returned non-retryable HTTP {exc.code}"
                ) from exc
            message = f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            message = str(exc)

        if attempt < max_attempts:
            delay = min(4 * (2 ** (attempt - 1)), 32)
            print(
                f"MARKET CONNECTION RETRY {attempt}/{max_attempts}: "
                f"{message}; waiting {delay}s"
            )
            time.sleep(delay)

    raise RuntimeError(
        f"Market endpoint unavailable after {max_attempts} attempts: {last_error}"
    )


def parse_markets(raw):
    result = []
    for symbol, item in raw.items():
        if not symbol.endswith("TMN") or symbol[:-3] in EXCLUDED:
            continue
        stats = item.get("stats") or {}
        try:
            price = float(stats.get("lastPrice") or 0)
            volume = float(stats.get("24h_quoteVolume") or 0)
            change = float(stats.get("24h_ch") or 0)
        except (TypeError, ValueError):
            continue
        if price > 0 and volume >= MIN_QUOTE_VOLUME_TMN:
            result.append({"symbol": symbol, "price": price,
                           "volume": volume, "change": change})
    result.sort(key=lambda x: x["volume"], reverse=True)
    return result


def fetch_history(symbol):
    end = int(time.time())
    params = urllib.parse.urlencode({
        "symbol": symbol,
        "resolution": CANDLE_RESOLUTION,
        "from": end - LOOKBACK_DAYS * 86400,
        "to": end
    })
    try:
        data = request_json(HISTORY_URL + "?" + params)
        if data.get("s") != "ok":
            return {"status": str(data.get("s", "NO_STATUS")).upper(),
                    "candles": [], "error": str(data.get("errmsg", ""))[:120]}
        stamps, closes = data.get("t") or [], data.get("c") or []
        candles = []
        for stamp, close in zip(stamps, closes):
            stamp, close = int(stamp), float(close)
            if stamp + 3600 <= end and close > 0:
                candles.append((stamp, close))
        candles.sort()
        # De-duplicate candle timestamps.
        unique = {}
        for stamp, close in candles:
            unique[stamp] = close
        candles = [(t, unique[t]) for t in sorted(unique)]
        return {"status": "OK", "candles": candles, "error": ""}
    except urllib.error.HTTPError as exc:
        return {"status": "HTTP_ERROR", "candles": [], "error": str(exc.code)}
    except Exception as exc:
        return {"status": "FETCH_ERROR", "candles": [], "error": str(exc)[:120]}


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
    gains, losses = [], []
    for i in range(1, len(values)):
        delta = values[i] - values[i - 1]
        gains.append(max(delta, 0))
        losses.append(max(-delta, 0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


def signal_at(closes, index, strategy):
    # All indicators use data ending at index; execution is at next candle open/close proxy.
    window = closes[:index + 1]
    if len(window) < 30:
        return False
    fast = ema(window, 8)
    slow = ema(window, 21)
    prior_fast = ema(window[:-1], 8)
    prior_slow = ema(window[:-1], 21)
    strength = rsi(window, 14)
    if None in (fast, slow, prior_fast, prior_slow, strength):
        return False
    if strategy == "EMA_CROSS_RSI":
        return prior_fast <= prior_slow and fast > slow and 45 <= strength <= 68
    if strategy == "MOMENTUM_PULLBACK":
        # Uptrend remains intact; pullback recovers above fast EMA without overbought RSI.
        return fast > slow and window[-2] <= prior_fast and window[-1] > fast and 42 <= strength <= 65
    return False


def simulate(candles, strategy):
    closes = [c[1] for c in candles]
    trades = []
    i = 30
    while i < len(closes) - 1:
        if not signal_at(closes, i, strategy):
            i += 1
            continue
        entry_raw = closes[i + 1]
        entry = entry_raw * (1 + SLIPPAGE_PER_SIDE) * (1 + FEE_PER_SIDE)
        exit_index = None
        exit_raw = None
        reason = "MAX_HOLD"
        last_index = min(len(closes) - 1, i + 1 + MAX_HOLD_BARS)
        for j in range(i + 2, last_index + 1):
            mark = closes[j]
            net_mark = mark * (1 - SLIPPAGE_PER_SIDE) * (1 - FEE_PER_SIDE)
            ret = net_mark / entry - 1
            if ret <= -STOP_LOSS_PCT:
                exit_index, exit_raw, reason = j, mark, "STOP_LOSS"
                break
            if ret >= TAKE_PROFIT_PCT:
                exit_index, exit_raw, reason = j, mark, "TAKE_PROFIT"
                break
        if exit_index is None:
            exit_index, exit_raw = last_index, closes[last_index]
        exit_value = exit_raw * (1 - SLIPPAGE_PER_SIDE) * (1 - FEE_PER_SIDE)
        net_return = exit_value / entry - 1
        trades.append({
            "entry_time": candles[i + 1][0],
            "exit_time": candles[exit_index][0],
            "net_return_pct": net_return * 100,
            "reason": reason
        })
        i = exit_index + 1
    if not trades:
        return {"trades": 0, "wins": 0, "losses": 0,
                "win_rate_pct": 0, "net_compound_pct": 0,
                "avg_trade_pct": 0, "profit_factor": 0,
                "max_trade_loss_pct": 0, "gross_profit_pct": 0, "gross_loss_pct": 0}
    returns = [t["net_return_pct"] / 100 for t in trades]
    wins = [x for x in returns if x > 0]
    losses = [x for x in returns if x < 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    compound = 1.0
    for ret in returns:
        compound *= 1 + ret
    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(len(wins) / len(trades) * 100, 2),
        "net_compound_pct": round((compound - 1) * 100, 3),
        "avg_trade_pct": round(sum(returns) / len(returns) * 100, 3),
        "profit_factor": round(gross_win / gross_loss, 3) if gross_loss else (99 if gross_win else 0),
        "max_trade_loss_pct": round(min(returns) * 100, 3),
        "gross_profit_pct": round(gross_win * 100, 6),
        "gross_loss_pct": round(gross_loss * 100, 6),
        "trades_detail": trades[-30:]
    }


def pooled_profit_factor(rows):
    """Pool all trade gains and losses instead of averaging per-market ratios."""
    gross_profit = sum(float(row.get("gross_profit_pct", 0)) for row in rows)
    gross_loss = sum(float(row.get("gross_loss_pct", 0)) for row in rows)
    if gross_loss <= 0:
        return 99.0 if gross_profit > 0 else 0.0
    return round(gross_profit / gross_loss, 3)


def load_previous_state():
    if not V8_STATE_FILE.exists():
        return {"capital_tmn": None, "risk_lock": True, "note": "V8 state not present"}
    try:
        old = json.loads(V8_STATE_FILE.read_text(encoding="utf-8"))
        return {
            "capital_tmn": old.get("cash_tmn"),
            "risk_lock": bool(old.get("risk_lock", True)),
            "source_version": old.get("version")
        }
    except Exception as exc:
        return {"capital_tmn": None, "risk_lock": True,
                "note": "Could not read V8 state: " + str(exc)[:100]}


def main():
    print("=" * 58)
    print("WALLEX AUTO TRADER V9")
    print("STRATEGY RESEARCH + HISTORICAL PAPER SIMULATION ONLY")
    print("=" * 58)
    try:
        raw = fetch_markets()
    except Exception as exc:
        failure = {
            "version": 9,
            "generated_utc": utc_now().isoformat(),
            "status": "DATA_UNAVAILABLE",
            "stage": "public_market_metadata",
            "error": str(exc)[:1000],
            "lookback_days": LOOKBACK_DAYS,
            "entries_enabled": False,
            "real_trading": False,
            "withdrawals": False,
            "risk_lock": True,
            "note": "No cached or fabricated market data was used; prior research state was preserved."
        }
        Path("auto_trader_v9_fetch_failure.json").write_text(
            json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("V9 DATA FAILURE REPORT SAVED")
        raise
    markets = parse_markets(raw)[:MAX_MARKETS_FOR_BACKTEST]
    if not markets:
        raise RuntimeError("No liquid TMN markets available for research")
    print("TOTAL EXCHANGE MARKETS:", len(raw))
    print("LIQUID TMN MARKETS SELECTED:", len(markets))
    print("LOOKBACK DAYS:", LOOKBACK_DAYS)
    print("CANDLE RESOLUTION: 60 MINUTES")
    print("FEES/SLIPPAGE INCLUDED:", FEE_PER_SIDE, "/", SLIPPAGE_PER_SIDE)

    results = {name: [] for name in STRATEGIES}
    status_counts = {}
    valid_markets = 0
    for index, market in enumerate(markets, start=1):
        symbol = market["symbol"]
        history = fetch_history(symbol)
        status_counts[history["status"]] = status_counts.get(history["status"], 0) + 1
        candles = history["candles"]
        if history["status"] == "OK" and len(candles) >= 80:
            valid_markets += 1
            for strategy in STRATEGIES:
                report = simulate(candles, strategy)
                report["symbol"] = symbol
                report["candles"] = len(candles)
                results[strategy].append(report)
        else:
            print(f"SKIP {symbol}: {history['status']} candles={len(candles)} {history['error']}")
        if index < len(markets):
            time.sleep(REQUEST_PAUSE)

    print("HISTORY REQUEST STATUS:", json.dumps(status_counts, sort_keys=True))
    print("MARKETS WITH >=80 COMPLETED HOURLY CANDLES:", valid_markets, "/", len(markets))
    summaries = {}
    for strategy, rows in results.items():
        traded = [r for r in rows if r["trades"] > 0]
        all_trades = sum(r["trades"] for r in rows)
        all_wins = sum(r["wins"] for r in rows)
        # Compound market outcomes are not pooled as if capital could be invested in all simultaneously.
        avg_net = (sum(r["net_compound_pct"] for r in traded) / len(traded)) if traded else 0
        profitable_markets = sum(1 for r in traded if r["net_compound_pct"] > 0)
        summary = {
            "markets_tested": len(rows),
            "markets_with_trades": len(traded),
            "total_simulated_trades": all_trades,
            "wins": all_wins,
            "losses": all_trades - all_wins,
            "aggregate_win_rate_pct": round(all_wins / all_trades * 100, 2) if all_trades else 0,
            "profitable_markets": profitable_markets,
            "average_market_compound_return_pct": round(avg_net, 3),
            "median_market_compound_return_pct": round(
                sorted(r["net_compound_pct"] for r in traded)[len(traded)//2], 3
            ) if traded else 0,
            "profit_factor_average": round(
                sum(r["profit_factor"] for r in traded) / len(traded), 3
            ) if traded else 0,
            "pooled_profit_factor": pooled_profit_factor(traded)
        }
        summaries[strategy] = summary
        print("STRATEGY", strategy, json.dumps(summary, sort_keys=True))
        leaders = sorted(traded, key=lambda x: x["net_compound_pct"], reverse=True)[:5]
        for row in leaders:
            print("TOP", strategy, row["symbol"],
                  "trades=", row["trades"],
                  "net_compound_pct=", row["net_compound_pct"],
                  "win_rate_pct=", row["win_rate_pct"],
                  "profit_factor=", row["profit_factor"])

    # Conservative pass criteria; no automatic unlock.
    qualification = {}
    for strategy, summary in summaries.items():
        qualification[strategy] = bool(
            summary["total_simulated_trades"] >= 30
            and summary["aggregate_win_rate_pct"] >= 50
            and summary["profitable_markets"] >= 5
            and summary["average_market_compound_return_pct"] > 0
            and summary["pooled_profit_factor"] >= 1.2
        )
    previous = load_previous_state()
    output = {
        "version": 9,
        "time": utc_now().isoformat(),
        "lookback_days": LOOKBACK_DAYS,
        "markets_selected": len(markets),
        "valid_markets": valid_markets,
        "history_status_counts": status_counts,
        "strategy_summaries": summaries,
        "strategy_qualification": qualification,
        "entries_enabled": False,
        "real_trading": False,
        "withdrawals": False,
        "risk_lock": True,
        "previous_v8_context": previous
    }
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)
    print("QUALIFICATION:", json.dumps(qualification, sort_keys=True))
    print("AUTOMATIC UNLOCK: DISABLED")
    print("PAPER ORDERS: DISABLED")
    print("REAL TRADING: DISABLED")
    print("RISK LOCK: TRUE")
    print("V9 RESEARCH STATE SAVED")


if __name__ == "__main__":
    main()
