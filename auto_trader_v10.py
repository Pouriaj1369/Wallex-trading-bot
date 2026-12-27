import json
import math
import time
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

# WALLEX AUTO TRADER V10
# OHLCV research with chronological out-of-sample validation.
# Public endpoints only. No private API, orders, or trading actions.
# This script does not read or modify V8/V9 trading ledgers.

MARKETS_URL = "https://api.wallex.ir/v1/markets"
HISTORY_URL = "https://api.wallex.ir/v1/udf/history"
REPORT_FILE = Path("auto_trader_v10_report.json")
RESOLUTION = "60"
LOOKBACK_DAYS = 90
REQUEST_TIMEOUT = 25
REQUEST_PAUSE = 0.10
MIN_QUOTE_VOLUME_TMN = 1_000_000_000
MAX_MARKETS = 40
MIN_CANDLES = 300
TRAIN_FRACTION = 0.70
FEE = 0.003
SLIPPAGE = 0.002
STOP_LOSS = 0.02
TAKE_PROFIT = 0.04
MAX_HOLD_BARS = 36
RISK_FRACTION_PER_TRADE = 0.01
START_EQUITY = 100_000.0
EXCLUDED = {"USDT", "USDC", "DAI", "EUR", "TRY"}
STRATEGIES = ("EMA_CROSS_RSI", "TREND_PULLBACK", "DONCHIAN_BREAKOUT")


def now():
    return datetime.now(timezone.utc)


def request_json(url, timeout=REQUEST_TIMEOUT):
    req = urllib.request.Request(
        url, headers={"User-Agent": "Wallex-AutoTrader-V10-Research",
                      "Accept": "application/json", "Connection": "close"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_markets():
    last = None
    for attempt in range(1, 4):
        try:
            data = request_json(MARKETS_URL, 60)
            if not data.get("success"):
                raise RuntimeError("Market endpoint success=false")
            symbols = data.get("result", {}).get("symbols", {})
            if not isinstance(symbols, dict) or not symbols:
                raise RuntimeError("No market symbols")
            return symbols
        except Exception as exc:
            last = exc
            print(f"MARKET RETRY {attempt}/3: {exc}")
            if attempt < 3:
                time.sleep(attempt * 3)
    raise RuntimeError(f"Market fetch failed: {last}")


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


def fetch_ohlc(symbol):
    end = int(time.time())
    params = urllib.parse.urlencode({
        "symbol": symbol, "resolution": RESOLUTION,
        "from": end - LOOKBACK_DAYS * 86400, "to": end
    })
    try:
        data = request_json(HISTORY_URL + "?" + params)
        if data.get("s") != "ok":
            return "NO_DATA", [], str(data.get("errmsg", ""))[:120]
        fields = [data.get(k) or [] for k in ("t", "o", "h", "l", "c")]
        candles = []
        for values in zip(*fields):
            stamp, opn, high, low, close = values
            stamp = int(stamp)
            opn, high, low, close = map(float, (opn, high, low, close))
            # Exclude incomplete current hourly candle.
            if stamp + 3600 > end:
                continue
            if min(opn, high, low, close) <= 0 or high < max(opn, close, low) or low > min(opn, close, high):
                continue
            candles.append({"t": stamp, "o": opn, "h": high, "l": low, "c": close})
        unique = {x["t"]: x for x in candles}
        candles = [unique[t] for t in sorted(unique)]
        return "OK", candles, ""
    except urllib.error.HTTPError as exc:
        return "HTTP_ERROR", [], str(exc.code)
    except Exception as exc:
        return "FETCH_ERROR", [], str(exc)[:120]


def ema(values, period):
    if len(values) < period:
        return None
    alpha = 2.0 / (period + 1)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = alpha * value + (1 - alpha) * result
    return result


def rsi(values, period=14):
    if len(values) <= period:
        return None
    changes = [values[i] - values[i-1] for i in range(1, len(values))]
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


def make_signal(candles, i, strategy):
    closes = [x["c"] for x in candles[:i+1]]
    if len(closes) < 60:
        return False
    fast, slow = ema(closes, 9), ema(closes, 26)
    prev_fast, prev_slow = ema(closes[:-1], 9), ema(closes[:-1], 26)
    strength = rsi(closes, 14)
    if None in (fast, slow, prev_fast, prev_slow, strength):
        return False
    if strategy == "EMA_CROSS_RSI":
        return prev_fast <= prev_slow and fast > slow and 48 <= strength <= 68
    if strategy == "TREND_PULLBACK":
        return fast > slow and closes[-2] <= prev_fast and closes[-1] > fast and 42 <= strength <= 62
    if strategy == "DONCHIAN_BREAKOUT":
        prior_high = max(x["h"] for x in candles[i-20:i])
        return fast > slow and candles[i]["c"] > prior_high and 50 <= strength <= 72
    return False


def execute_split(candles, start, end, strategy):
    # Signals only use closed candles through i. Entry is next candle OPEN.
    # If stop and target both touch in one candle, conservatively assume stop first.
    equity = START_EQUITY
    peak = equity
    max_dd = 0.0
    trades = []
    i = max(start, 60)
    while i < end - 1:
        if not make_signal(candles, i, strategy):
            i += 1
            continue
        entry_bar = i + 1
        entry_raw = candles[entry_bar]["o"]
        entry_price = entry_raw * (1 + SLIPPAGE) * (1 + FEE)
        stop_price = entry_raw * (1 - STOP_LOSS)
        target_price = entry_raw * (1 + TAKE_PROFIT)
        risk_cash = equity * RISK_FRACTION_PER_TRADE
        quantity = risk_cash / max(entry_price - stop_price, entry_price * 0.0001)
        # Position notional capped to one unit of current equity.
        quantity = min(quantity, equity / entry_price)
        exit_idx = min(end - 1, entry_bar + MAX_HOLD_BARS)
        exit_raw = candles[exit_idx]["c"]
        reason = "TIME_EXIT"
        for j in range(entry_bar, exit_idx + 1):
            bar = candles[j]
            hit_stop = bar["l"] <= stop_price
            hit_target = bar["h"] >= target_price
            if hit_stop:
                exit_idx, exit_raw, reason = j, stop_price, "STOP"
                break
            if hit_target:
                exit_idx, exit_raw, reason = j, target_price, "TARGET"
                break
        exit_fill = exit_raw * (1 - SLIPPAGE) * (1 - FEE)
        trade_pnl = quantity * (exit_fill - entry_price)
        equity += trade_pnl
        trades.append({"entry_time": candles[entry_bar]["t"],
                       "exit_time": candles[exit_idx]["t"],
                       "net_pnl": trade_pnl,
                       "return_pct_on_equity": trade_pnl / max(equity - trade_pnl, 1) * 100,
                       "reason": reason})
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak * 100)
        i = exit_idx + 1
    wins = [t for t in trades if t["net_pnl"] > 0]
    losses = [t for t in trades if t["net_pnl"] < 0]
    gross_win = sum(t["net_pnl"] for t in wins)
    gross_loss = abs(sum(t["net_pnl"] for t in losses))
    return {
        "trades": len(trades), "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(len(wins) / len(trades) * 100, 2) if trades else 0,
        "net_return_pct": round((equity / START_EQUITY - 1) * 100, 3),
        "profit_factor": round(gross_win / gross_loss, 3) if gross_loss else (99 if gross_win else 0),
        "max_drawdown_pct": round(max_dd, 3),
        "ending_equity": round(equity, 2),
        "trade_log": trades[-20:]
    }


def buy_hold(candles, start, end):
    if end <= start + 1:
        return 0.0
    buy = candles[start+1]["o"] * (1 + SLIPPAGE) * (1 + FEE)
    sell = candles[end-1]["c"] * (1 - SLIPPAGE) * (1 - FEE)
    return round((sell / buy - 1) * 100, 3)


def aggregate(rows):
    tested = [x for x in rows if x["oos"]["trades"] > 0]
    n = sum(x["oos"]["trades"] for x in rows)
    wins = sum(x["oos"]["wins"] for x in rows)
    net = [x["oos"]["net_return_pct"] for x in tested]
    return {
        "markets_tested": len(rows),
        "markets_with_oos_trades": len(tested),
        "oos_trades": n,
        "oos_win_rate_pct": round(wins / n * 100, 2) if n else 0,
        "profitable_oos_markets": sum(1 for v in net if v > 0),
        "average_oos_market_return_pct": round(sum(net) / len(net), 3) if net else 0,
        "median_oos_market_return_pct": round(sorted(net)[len(net)//2], 3) if net else 0,
        "average_oos_profit_factor": round(
            sum(x["oos"]["profit_factor"] for x in tested) / len(tested), 3
        ) if tested else 0,
        "average_oos_max_drawdown_pct": round(
            sum(x["oos"]["max_drawdown_pct"] for x in tested) / len(tested), 3
        ) if tested else 0,
        "average_buy_hold_return_pct": round(
            sum(x["buy_hold_oos_pct"] for x in rows) / len(rows), 3
        ) if rows else 0
    }


def main():
    print("=" * 60)
    print("WALLEX AUTO TRADER V10")
    print("OHLC + CHRONOLOGICAL OUT-OF-SAMPLE RESEARCH ONLY")
    print("=" * 60)
    raw = fetch_markets()
    markets = select_markets(raw)
    if not markets:
        raise RuntimeError("No qualifying liquid TMN markets")
    print("EXCHANGE MARKETS:", len(raw))
    print("LIQUID MARKETS SELECTED:", len(markets))
    print("LOOKBACK DAYS:", LOOKBACK_DAYS)
    print("TRAIN / OOS:", int(TRAIN_FRACTION*100), "/", int((1-TRAIN_FRACTION)*100))
    print("MAX MARKETS:", MAX_MARKETS, "MIN CANDLES:", MIN_CANDLES)

    all_results = {s: [] for s in STRATEGIES}
    status_counts = {}
    valid = 0
    for idx, symbol in enumerate(markets, 1):
        status, candles, error = fetch_ohlc(symbol)
        status_counts[status] = status_counts.get(status, 0) + 1
        if status != "OK" or len(candles) < MIN_CANDLES:
            print(f"SKIP {symbol}: {status}; candles={len(candles)}; {error}")
        else:
            valid += 1
            split = int(len(candles) * TRAIN_FRACTION)
            # Each strategy is evaluated on the same untouched chronological OOS tail.
            for strategy in STRATEGIES:
                train = execute_split(candles, 60, split, strategy)
                oos = execute_split(candles, max(60, split-60), len(candles), strategy)
                # OOS warm-up uses prior training candles for indicators, but trading begins at split.
                # Re-run with a dedicated start boundary and shared history below.
                oos = execute_split(candles, split-1, len(candles), strategy)
                all_results[strategy].append({
                    "symbol": symbol, "candles": len(candles),
                    "train": {k:v for k,v in train.items() if k != "trade_log"},
                    "oos": {k:v for k,v in oos.items() if k != "trade_log"},
                    "oos_trade_log": oos["trade_log"],
                    "buy_hold_oos_pct": buy_hold(candles, split-1, len(candles))
                })
        if idx < len(markets):
            time.sleep(REQUEST_PAUSE)

    print("HISTORY STATUS:", json.dumps(status_counts, sort_keys=True))
    print("VALID MARKETS:", valid, "/", len(markets))
    summaries = {}
    qualification = {}
    for strategy, rows in all_results.items():
        summary = aggregate(rows)
        summaries[strategy] = summary
        # Require meaningful OOS sample, positive average, breadth and PF.
        qualification[strategy] = bool(
            summary["oos_trades"] >= 50
            and summary["oos_win_rate_pct"] >= 45
            and summary["profitable_oos_markets"] >= 5
            and summary["average_oos_market_return_pct"] > 0
            and summary["average_oos_profit_factor"] >= 1.2
            and summary["average_oos_max_drawdown_pct"] <= 12
        )
        print("STRATEGY", strategy, json.dumps(summary, sort_keys=True))
        leaders = sorted(rows, key=lambda x: x["oos"]["net_return_pct"], reverse=True)[:5]
        for row in leaders:
            print("OOS TOP", strategy, row["symbol"],
                  "return=", row["oos"]["net_return_pct"],
                  "trades=", row["oos"]["trades"],
                  "PF=", row["oos"]["profit_factor"],
                  "buy_hold=", row["buy_hold_oos_pct"])

    report = {
        "version": 10, "generated_utc": now().isoformat(),
        "lookback_days": LOOKBACK_DAYS, "train_fraction": TRAIN_FRACTION,
        "markets_selected": len(markets), "valid_markets": valid,
        "history_status_counts": status_counts,
        "costs": {"fee_per_side": FEE, "slippage_per_side": SLIPPAGE},
        "risk_model": {"risk_per_trade_pct": RISK_FRACTION_PER_TRADE*100,
                       "stop_loss_pct": STOP_LOSS*100,
                       "take_profit_pct": TAKE_PROFIT*100,
                       "max_hold_bars": MAX_HOLD_BARS},
        "summaries": summaries, "qualification": qualification,
        "entries_enabled": False, "paper_orders": False,
        "real_trading": False, "withdrawals": False, "risk_lock": True,
        "note": "Research only. No automatic qualification unlock or trading."
    }
    tmp = REPORT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(REPORT_FILE)
    print("QUALIFICATION:", json.dumps(qualification, sort_keys=True))
    print("PAPER ORDERS: DISABLED")
    print("REAL TRADING: DISABLED")
    print("RISK LOCK: TRUE")
    print("V10 REPORT SAVED")


if __name__ == "__main__":
    main()
