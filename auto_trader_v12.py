import json
import time
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

# WALLEX AUTO TRADER V12
# Predeclared parameter robustness + untouched chronological holdout.
# Public OHLC only. No private API, orders, paper ledger, or auto-unlock.

MARKETS_URL = "https://api.wallex.ir/v1/markets"
HISTORY_URL = "https://api.wallex.ir/v1/udf/history"
REPORT_FILE = Path("auto_trader_v12_report.json")
LOOKBACK_DAYS = 90
RESOLUTION = "60"
TIMEOUT = 25
PAUSE = 0.10
MIN_QUOTE_VOLUME_TMN = 1_000_000_000
MAX_MARKETS = 40
MIN_CANDLES = 300
TRAIN_FRACTION = 0.70
FEE = 0.003
SLIPPAGE = 0.002
STOP_LOSS = 0.02
TAKE_PROFIT = 0.04
MAX_HOLD_BARS = 36
RISK_FRACTION = 0.01
START_EQUITY = 100_000.0
BENCHMARK_EXPOSURE = 0.50
EXCLUDED = {"USDT", "USDC", "DAI", "EUR", "TRY"}

# Fixed before the final holdout is observed; no parameter is selected on OOS.
CANDIDATES = [
    {"name": "EMA_8_21_RSI_45_65", "kind": "ema", "fast": 8, "slow": 21, "rsi_low": 45, "rsi_high": 65, "trend": False},
    {"name": "EMA_9_26_RSI_48_68", "kind": "ema", "fast": 9, "slow": 26, "rsi_low": 48, "rsi_high": 68, "trend": False},
    {"name": "EMA_12_36_RSI_45_65", "kind": "ema", "fast": 12, "slow": 36, "rsi_low": 45, "rsi_high": 65, "trend": False},
    {"name": "EMA_8_21_TREND_FILTER", "kind": "ema", "fast": 8, "slow": 21, "rsi_low": 45, "rsi_high": 65, "trend": True},
    {"name": "EMA_9_26_TREND_FILTER", "kind": "ema", "fast": 9, "slow": 26, "rsi_low": 48, "rsi_high": 68, "trend": True},
    {"name": "DONCHIAN_20_RSI", "kind": "donchian", "window": 20, "rsi_low": 50, "rsi_high": 72, "trend": False},
    {"name": "DONCHIAN_30_TREND", "kind": "donchian", "window": 30, "rsi_low": 48, "rsi_high": 70, "trend": True},
    {"name": "DONCHIAN_40_TREND", "kind": "donchian", "window": 40, "rsi_low": 48, "rsi_high": 70, "trend": True},
]


def request_json(url, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": "Wallex-AutoTrader-V12-Research", "Accept": "application/json", "Connection": "close"})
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
    params = urllib.parse.urlencode({"symbol": symbol, "resolution": RESOLUTION, "from": end - LOOKBACK_DAYS * 86400, "to": end})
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
            if stamp + 3600 > end or min(opn, high, low, close) <= 0:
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


def make_signal(candles, i, cfg):
    closes = [x["c"] for x in candles[:i + 1]]
    if len(closes) < max(60, cfg.get("window", 0) + 2):
        return False
    strength = rsi(closes, 14)
    if strength is None or not cfg["rsi_low"] <= strength <= cfg["rsi_high"]:
        return False
    trend_ok = True
    if cfg.get("trend"):
        trend50 = ema(closes, 50)
        trend_ok = trend50 is not None and closes[-1] > trend50
    if not trend_ok:
        return False
    if cfg["kind"] == "ema":
        fast = ema(closes, cfg["fast"])
        slow = ema(closes, cfg["slow"])
        prev_fast = ema(closes[:-1], cfg["fast"])
        prev_slow = ema(closes[:-1], cfg["slow"])
        return None not in (fast, slow, prev_fast, prev_slow) and prev_fast <= prev_slow and fast > slow
    prior_high = max(x["h"] for x in candles[i - cfg["window"]:i])
    return closes[-1] > prior_high


def simulate(candles, start, end, cfg):
    equity = START_EQUITY
    peak = equity
    max_dd = 0.0
    trades = []
    i = max(start, 60)
    while i < end - 1:
        if not make_signal(candles, i, cfg):
            i += 1
            continue
        entry_bar = i + 1
        entry_raw = candles[entry_bar]["o"]
        entry_fill = entry_raw * (1 + SLIPPAGE) * (1 + FEE)
        stop = entry_raw * (1 - STOP_LOSS)
        target = entry_raw * (1 + TAKE_PROFIT)
        risk_cash = equity * RISK_FRACTION
        per_unit_risk = max(entry_fill - stop * (1 - SLIPPAGE) * (1 - FEE), entry_fill * 0.0001)
        qty = min(risk_cash / per_unit_risk, equity / entry_fill)
        last_bar = min(end - 1, entry_bar + MAX_HOLD_BARS)
        exit_bar, exit_raw, reason = last_bar, candles[last_bar]["c"], "TIME_EXIT"
        for j in range(entry_bar, last_bar + 1):
            bar = candles[j]
            hit_stop = bar["l"] <= stop
            hit_target = bar["h"] >= target
            if hit_stop:
                exit_bar, exit_raw, reason = j, stop, "STOP"
                break
            if hit_target:
                exit_bar, exit_raw, reason = j, target, "TARGET"
                break
        exit_fill = exit_raw * (1 - SLIPPAGE) * (1 - FEE)
        pnl = qty * (exit_fill - entry_fill)
        equity += pnl
        trades.append({"entry_time": candles[entry_bar]["t"], "exit_time": candles[exit_bar]["t"], "pnl": pnl, "reason": reason})
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak * 100)
        i = exit_bar + 1
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] < 0]
    return {"trades": len(trades), "wins": len(wins), "net_pnl": sum(t["pnl"] for t in trades),
            "return_pct": (equity / START_EQUITY - 1) * 100,
            "gross_profit": sum(t["pnl"] for t in wins),
            "gross_loss": abs(sum(t["pnl"] for t in losses)),
            "max_drawdown_pct": max_dd, "trade_log": trades}


def benchmark(candles, start, end):
    if end <= start + 1:
        return 0.0
    buy = candles[start + 1]["o"] * (1 + SLIPPAGE) * (1 + FEE)
    sell = candles[end - 1]["c"] * (1 - SLIPPAGE) * (1 - FEE)
    return (sell / buy - 1) * BENCHMARK_EXPOSURE * 100


def aggregate(rows):
    trades = [t for row in rows for t in row["oos"]["trade_log"]]
    wins = sum(t["pnl"] > 0 for t in trades)
    gp = sum(t["pnl"] for t in trades if t["pnl"] > 0)
    gl = abs(sum(t["pnl"] for t in trades if t["pnl"] < 0))
    returns = [r["oos"]["return_pct"] for r in rows]
    benchmarks = [r["benchmark_oos_pct"] for r in rows]
    dd = [r["oos"]["max_drawdown_pct"] for r in rows]
    train_returns = [r["train"]["return_pct"] for r in rows]
    return {
        "markets_tested": len(rows),
        "oos_trades": len(trades),
        "oos_win_rate_pct": round(wins / len(trades) * 100, 2) if trades else 0,
        "pooled_profit_factor": round(gp / gl, 3) if gl else None,
        "gross_profit_tmn": round(gp, 2), "gross_loss_tmn": round(gl, 2),
        "profitable_oos_markets": sum(x > 0 for x in returns),
        "average_oos_market_return_pct": round(sum(returns) / len(returns), 3) if returns else 0,
        "median_oos_market_return_pct": round(sorted(returns)[len(returns)//2], 3) if returns else 0,
        "average_train_market_return_pct": round(sum(train_returns) / len(train_returns), 3) if train_returns else 0,
        "average_risk_matched_buy_hold_pct": round(sum(benchmarks) / len(benchmarks), 3) if benchmarks else 0,
        "excess_vs_buy_hold_pct": round((sum(returns) / len(returns) - sum(benchmarks) / len(benchmarks)), 3) if returns else 0,
        "average_oos_max_drawdown_pct": round(sum(dd) / len(dd), 3) if dd else 0
    }


def main():
    print("=" * 62)
    print("WALLEX AUTO TRADER V12")
    print("PARAMETER ROBUSTNESS / UNTOUCHED CHRONOLOGICAL HOLDOUT")
    print("=" * 62)
    raw = fetch_markets()
    markets = select_markets(raw)
    if not markets:
        raise RuntimeError("No liquid TMN markets selected")
    print("EXCHANGE MARKETS:", len(raw))
    print("LIQUID MARKETS SELECTED:", len(markets))
    print("LOOKBACK DAYS:", LOOKBACK_DAYS)
    print("TRAIN / FINAL OOS:", int(TRAIN_FRACTION * 100), "/", int((1 - TRAIN_FRACTION) * 100))
    print("PREDECLARED PARAMETER SETS:", len(CANDIDATES))
    print("FEE/SLIPPAGE PER SIDE:", FEE, "/", SLIPPAGE)
    status_counts = {}
    results = {cfg["name"]: [] for cfg in CANDIDATES}
    valid = 0
    for idx, symbol in enumerate(markets, 1):
        status, candles, error = fetch_ohlc(symbol)
        status_counts[status] = status_counts.get(status, 0) + 1
        if status != "OK" or len(candles) < MIN_CANDLES:
            print(f"SKIP {symbol}: {status}; candles={len(candles)}; {error}")
        else:
            valid += 1
            split = int(len(candles) * TRAIN_FRACTION)
            for cfg in CANDIDATES:
                train = simulate(candles, 60, split, cfg)
                oos = simulate(candles, split, len(candles), cfg)
                results[cfg["name"]].append({
                    "symbol": symbol, "candles": len(candles),
                    "train": {k: v for k, v in train.items() if k != "trade_log"},
                    "oos": oos,
                    "benchmark_oos_pct": benchmark(candles, split, len(candles))
                })
        if idx < len(markets):
            time.sleep(PAUSE)
    print("HISTORY STATUS:", json.dumps(status_counts, sort_keys=True))
    print("VALID MARKETS:", valid, "/", len(markets))
    summaries = {}
    for cfg in CANDIDATES:
        rows = results[cfg["name"]]
        summary = aggregate(rows)
        summaries[cfg["name"]] = summary
        print("CANDIDATE", cfg["name"], json.dumps(summary, sort_keys=True))
    # No automatic selection/unlock. Qualification requires independent OOS strength
    # and positive training performance; this remains a research diagnostic only.
    qualification = {}
    for name, s in summaries.items():
        qualification[name] = bool(
            s["oos_trades"] >= 100
            and s["oos_win_rate_pct"] >= 45
            and s["pooled_profit_factor"] is not None
            and s["pooled_profit_factor"] >= 1.2
            and s["profitable_oos_markets"] >= max(8, int(valid * 0.50))
            and s["excess_vs_buy_hold_pct"] > 0
            and s["average_oos_max_drawdown_pct"] <= 8
            and s["average_train_market_return_pct"] > 0
        )
    report = {
        "version": 12, "generated_utc": datetime.now(timezone.utc).isoformat(),
        "lookback_days": LOOKBACK_DAYS, "train_fraction": TRAIN_FRACTION,
        "markets_selected": len(markets), "valid_markets": valid,
        "history_status_counts": status_counts, "candidate_parameters": CANDIDATES,
        "costs": {"fee_per_side": FEE, "slippage_per_side": SLIPPAGE},
        "risk_model": {"risk_per_trade_pct": RISK_FRACTION * 100,
                       "stop_loss_pct": STOP_LOSS * 100,
                       "take_profit_pct": TAKE_PROFIT * 100,
                       "max_hold_bars": MAX_HOLD_BARS},
        "benchmark": {"type": "BUY_AND_HOLD", "risk_matched_exposure_pct": BENCHMARK_EXPOSURE * 100},
        "summaries": summaries, "qualification": qualification,
        "entries_enabled": False, "paper_orders": False,
        "real_trading": False, "withdrawals": False, "risk_lock": True,
        "note": "Final 30 percent is chronological holdout. Candidate parameters are fixed in advance; no OOS-based selection. Independent per-market simulations are not a live portfolio."
    }
    tmp = REPORT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(REPORT_FILE)
    print("QUALIFICATION:", json.dumps(qualification, sort_keys=True))
    print("PAPER ORDERS: DISABLED")
    print("REAL TRADING: DISABLED")
    print("RISK LOCK: TRUE")
    print("V12 REPORT SAVED")


if __name__ == "__main__":
    main()
