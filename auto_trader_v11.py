import json
import time
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

# WALLEX AUTO TRADER V11
# Robust multi-fold walk-forward research. Public data only.
# No private API, no orders, no paper ledger writes, no automatic unlock.

MARKETS_URL = "https://api.wallex.ir/v1/markets"
HISTORY_URL = "https://api.wallex.ir/v1/udf/history"
REPORT_FILE = Path("auto_trader_v11_report.json")
RESOLUTION = "60"
LOOKBACK_DAYS = 90
REQUEST_TIMEOUT = 25
REQUEST_PAUSE = 0.10
MIN_QUOTE_VOLUME_TMN = 1_000_000_000
MAX_MARKETS = 40
MIN_CANDLES = 300
FEE = 0.003
SLIPPAGE = 0.002
STOP_LOSS = 0.02
TAKE_PROFIT = 0.04
MAX_HOLD_BARS = 36
RISK_FRACTION = 0.01
START_EQUITY = 100_000.0
BENCHMARK_EXPOSURE = min(1.0, RISK_FRACTION / STOP_LOSS)
FOLDS = 3
EXCLUDED = {"USDT", "USDC", "DAI", "EUR", "TRY"}
STRATEGIES = ("EMA_CROSS_RSI", "DONCHIAN_BREAKOUT")


def utc_now():
    return datetime.now(timezone.utc)


def request_json(url, timeout=REQUEST_TIMEOUT):
    req = urllib.request.Request(
        url, headers={"User-Agent": "Wallex-AutoTrader-V11-Research",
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
            if stamp + 3600 > end:
                continue
            if min(opn, high, low, close) <= 0:
                continue
            if high < max(opn, close, low) or low > min(opn, close, high):
                continue
            candles.append({"t": stamp, "o": opn, "h": high, "l": low, "c": close})
        unique = {x["t"]: x for x in candles}
        return "OK", [unique[t] for t in sorted(unique)], ""
    except urllib.error.HTTPError as exc:
        return "HTTP_ERROR", [], str(exc.code)
    except Exception as exc:
        return "FETCH_ERROR", [], str(exc)[:120]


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
    if strategy == "DONCHIAN_BREAKOUT":
        prior_high = max(x["h"] for x in candles[i-20:i])
        return fast > slow and candles[i]["c"] > prior_high and 50 <= strength <= 72
    return False


def simulate_fold(candles, start, end, strategy):
    # start/end are candle indexes; end is exclusive.
    # Indicator warm-up uses historical candles before start, but trades cannot.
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
        entry_fill = entry_raw * (1 + SLIPPAGE) * (1 + FEE)
        stop_trigger = entry_raw * (1 - STOP_LOSS)
        target_trigger = entry_raw * (1 + TAKE_PROFIT)
        risk_cash = equity * RISK_FRACTION
        per_unit_risk = max(entry_fill - stop_trigger * (1 - SLIPPAGE) * (1 - FEE), entry_fill * 0.0001)
        qty = min(risk_cash / per_unit_risk, equity / entry_fill)
        last_bar = min(end - 1, entry_bar + MAX_HOLD_BARS)
        exit_bar = last_bar
        exit_raw = candles[last_bar]["c"]
        reason = "TIME_EXIT"
        for j in range(entry_bar, last_bar + 1):
            bar = candles[j]
            hit_stop = bar["l"] <= stop_trigger
            hit_target = bar["h"] >= target_trigger
            # Conservative intrabar ordering when both levels are touched.
            if hit_stop:
                exit_bar, exit_raw, reason = j, stop_trigger, "STOP"
                break
            if hit_target:
                exit_bar, exit_raw, reason = j, target_trigger, "TARGET"
                break
        exit_fill = exit_raw * (1 - SLIPPAGE) * (1 - FEE)
        pnl = qty * (exit_fill - entry_fill)
        equity += pnl
        trades.append({
            "entry_time": candles[entry_bar]["t"],
            "exit_time": candles[exit_bar]["t"],
            "pnl": pnl,
            "reason": reason
        })
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak * 100)
        i = exit_bar + 1

    wins = [x for x in trades if x["pnl"] > 0]
    losses = [x for x in trades if x["pnl"] < 0]
    return {
        "trades": len(trades), "wins": len(wins), "losses": len(losses),
        "net_pnl": sum(x["pnl"] for x in trades),
        "net_return_pct": (equity / START_EQUITY - 1) * 100,
        "gross_profit": sum(x["pnl"] for x in wins),
        "gross_loss": abs(sum(x["pnl"] for x in losses)),
        "max_drawdown_pct": max_dd,
        "ending_equity": equity,
        "trade_log": trades
    }


def benchmark(candles, start, end, exposure):
    if end <= start + 1:
        return 0.0
    buy = candles[start+1]["o"] * (1 + SLIPPAGE) * (1 + FEE)
    sell = candles[end-1]["c"] * (1 - SLIPPAGE) * (1 - FEE)
    return ((sell / buy - 1) * exposure) * 100


def pf_from_totals(gross_profit, gross_loss):
    if gross_loss <= 0:
        return None
    return round(gross_profit / gross_loss, 3)


def summarize(rows):
    all_trades = [t for row in rows for fold in row["folds"] for t in fold["trade_log"]]
    total = len(all_trades)
    wins = sum(1 for t in all_trades if t["pnl"] > 0)
    gross_profit = sum(t["pnl"] for t in all_trades if t["pnl"] > 0)
    gross_loss = abs(sum(t["pnl"] for t in all_trades if t["pnl"] < 0))
    market_returns = [row["avg_oos_return_pct"] for row in rows if row["total_oos_trades"] > 0]
    fold_returns = []
    for f in range(FOLDS):
        values = [row["folds"][f]["net_return_pct"] for row in rows
                  if len(row["folds"]) > f and row["folds"][f]["trades"] > 0]
        if values:
            fold_returns.append(round(sum(values) / len(values), 3))
    strategy_avg = sum(market_returns) / len(market_returns) if market_returns else 0
    benchmark_values = [row["avg_benchmark_risk_matched_pct"] for row in rows]
    benchmark_avg = sum(benchmark_values) / len(benchmark_values) if benchmark_values else 0
    return {
        "markets_tested": len(rows),
        "markets_with_trades": len(market_returns),
        "oos_trades": total,
        "oos_win_rate_pct": round(wins / total * 100, 2) if total else 0,
        "pooled_profit_factor": pf_from_totals(gross_profit, gross_loss),
        "gross_profit_tmn_per_market_simulation": round(gross_profit, 2),
        "gross_loss_tmn_per_market_simulation": round(gross_loss, 2),
        "profitable_markets": sum(1 for x in market_returns if x > 0),
        "average_market_oos_return_pct": round(strategy_avg, 3),
        "average_risk_matched_buy_hold_pct": round(benchmark_avg, 3),
        "excess_vs_risk_matched_buy_hold_pct": round(strategy_avg - benchmark_avg, 3),
        "average_market_max_drawdown_pct": round(
            sum(row["avg_oos_max_dd_pct"] for row in rows) / len(rows), 3
        ) if rows else 0,
        "fold_average_returns_pct": fold_returns,
        "positive_folds": sum(1 for x in fold_returns if x > 0)
    }


def main():
    print("=" * 62)
    print("WALLEX AUTO TRADER V11")
    print("MULTI-FOLD WALK-FORWARD / FAIR BENCHMARK RESEARCH ONLY")
    print("=" * 62)
    raw = fetch_markets()
    markets = select_markets(raw)
    if not markets:
        raise RuntimeError("No liquid TMN markets selected")
    print("EXCHANGE MARKETS:", len(raw))
    print("LIQUID MARKETS SELECTED:", len(markets))
    print("LOOKBACK DAYS:", LOOKBACK_DAYS)
    print("WALK-FORWARD OOS FOLDS:", FOLDS)
    print("RISK-MATCHED BUY & HOLD EXPOSURE:", round(BENCHMARK_EXPOSURE * 100, 2), "%")
    print("FEE/SLIPPAGE PER SIDE:", FEE, "/", SLIPPAGE)

    by_strategy = {s: [] for s in STRATEGIES}
    status_counts = {}
    valid = 0
    for idx, symbol in enumerate(markets, 1):
        status, candles, error = fetch_ohlc(symbol)
        status_counts[status] = status_counts.get(status, 0) + 1
        if status != "OK" or len(candles) < MIN_CANDLES:
            print(f"SKIP {symbol}: {status}; candles={len(candles)}; {error}")
        else:
            valid += 1
            n = len(candles)
            # Three contiguous, non-overlapping OOS folds after an initial warm-up period.
            first = int(n * 0.40)
            bounds = []
            for fold in range(FOLDS):
                start = int(first + (n - first) * fold / FOLDS)
                end = int(first + (n - first) * (fold + 1) / FOLDS)
                bounds.append((start, end))
            for strategy in STRATEGIES:
                fold_rows = []
                for start, end in bounds:
                    result = simulate_fold(candles, start, end, strategy)
                    result["trade_log"] = result.pop("trade_log")
                    fold_rows.append(result)
                active = [x for x in fold_rows if x["trades"] > 0]
                avg_return = sum(x["net_return_pct"] for x in active) / len(active) if active else 0
                avg_dd = sum(x["max_drawdown_pct"] for x in active) / len(active) if active else 0
                bench = [benchmark(candles, start, end, BENCHMARK_EXPOSURE)
                         for start, end in bounds]
                by_strategy[strategy].append({
                    "symbol": symbol,
                    "candles": n,
                    "folds": fold_rows,
                    "total_oos_trades": sum(x["trades"] for x in fold_rows),
                    "avg_oos_return_pct": avg_return,
                    "avg_oos_max_dd_pct": avg_dd,
                    "avg_benchmark_risk_matched_pct": sum(bench) / len(bench),
                    "benchmark_folds_pct": bench
                })
        if idx < len(markets):
            time.sleep(REQUEST_PAUSE)

    print("HISTORY STATUS:", json.dumps(status_counts, sort_keys=True))
    print("VALID MARKETS:", valid, "/", len(markets))
    summaries = {}
    qualification = {}
    for strategy, rows in by_strategy.items():
        summary = summarize(rows)
        summaries[strategy] = summary
        # Conservative gate: sufficient OOS trades, pooled PF, breadth,
        # positive edge over risk-matched passive benchmark, and fold consistency.
        qualification[strategy] = bool(
            summary["oos_trades"] >= 100
            and summary["oos_win_rate_pct"] >= 45
            and summary["pooled_profit_factor"] is not None
            and summary["pooled_profit_factor"] >= 1.2
            and summary["profitable_markets"] >= 8
            and summary["excess_vs_risk_matched_buy_hold_pct"] > 0
            and summary["average_market_max_drawdown_pct"] <= 8
            and summary["positive_folds"] >= 2
        )
        print("STRATEGY", strategy, json.dumps(summary, sort_keys=True))
        leaders = sorted(rows, key=lambda x: x["avg_oos_return_pct"], reverse=True)[:5]
        for row in leaders:
            print("TOP", strategy, row["symbol"],
                  "avg_oos=", round(row["avg_oos_return_pct"], 3),
                  "trades=", row["total_oos_trades"],
                  "risk_matched_buy_hold=", round(row["avg_benchmark_risk_matched_pct"], 3))

    report = {
        "version": 11,
        "generated_utc": utc_now().isoformat(),
        "lookback_days": LOOKBACK_DAYS,
        "markets_selected": len(markets),
        "valid_markets": valid,
        "history_status_counts": status_counts,
        "folds": FOLDS,
        "costs": {"fee_per_side": FEE, "slippage_per_side": SLIPPAGE},
        "risk_model": {"risk_per_trade_pct": RISK_FRACTION * 100,
                       "stop_loss_pct": STOP_LOSS * 100,
                       "take_profit_pct": TAKE_PROFIT * 100,
                       "max_hold_bars": MAX_HOLD_BARS},
        "benchmark": {"type": "BUY_AND_HOLD",
                      "risk_matched_exposure_pct": BENCHMARK_EXPOSURE * 100},
        "summaries": summaries,
        "qualification": qualification,
        "entries_enabled": False,
        "paper_orders": False,
        "real_trading": False,
        "withdrawals": False,
        "risk_lock": True,
        "note": "Research only; no automatic unlock. PF is pooled across all OOS trades; null means no losing trades, not infinite evidence."
    }
    tmp = REPORT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(REPORT_FILE)
    print("QUALIFICATION:", json.dumps(qualification, sort_keys=True))
    print("PAPER ORDERS: DISABLED")
    print("REAL TRADING: DISABLED")
    print("RISK LOCK: TRUE")
    print("V11 REPORT SAVED")


if __name__ == "__main__":
    main()
