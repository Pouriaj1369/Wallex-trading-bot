import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

MARKETS_URL = "https://api.wallex.ir/v1/markets"
HISTORY_URL = "https://api.wallex.ir/v1/udf/history"
REPORT = "auto_trader_v4_entry_replay_report.json"
LOOKBACK_DAYS = 30
RESOLUTION = "1"
BAR_SECONDS = 60
SCAN_SECONDS = 900
MAX_MARKETS = 20
MIN_VOLUME_TMN = 500_000_000
EXCLUDED = {"USDT", "USDC", "DAI", "EUR", "TRY"}
INITIAL_CASH = 1_000_000.0
ORDER_TMN = 25_000.0
FEE = 0.001
STOP_LOSS = 0.015
TAKE_PROFIT = 0.02
COOLDOWN_SCANS = 4
OLD_MIN_CHANGE, OLD_MAX_CHANGE, OLD_MIN_SCAN_RISE = 0.5, 8.0, 0.0015
NEW_MIN_CHANGE, NEW_MAX_CHANGE = 0.2, 5.0
NEW_MIN_RISE, NEW_MAX_RISE, NEW_MAX_LAST_RISE = 0.001, 0.01, 0.005


def request_json(url, timeout=90, attempts=6):
    """Fetch JSON with bounded exponential backoff for transient network failures."""
    req = urllib.request.Request(url, headers={
        "User-Agent": "Wallex-V4-Entry-Replay/1.1",
        "Accept": "application/json",
        "Connection": "close",
    })
    last_error = None
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            # Retry only throttling/server errors; permanent client errors fail fast.
            if exc.code not in (408, 425, 429, 500, 502, 503, 504):
                raise
            last_error = exc
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            try:
                delay = min(30, max(1, int(retry_after))) if retry_after else min(30, 2 ** attempt)
            except (TypeError, ValueError):
                delay = min(30, 2 ** attempt)
        except (urllib.error.URLError, TimeoutError, ssl.SSLError, ConnectionError) as exc:
            last_error = exc
            delay = min(30, 2 ** attempt)
        if attempt + 1 < attempts:
            print(f"Transient Wallex API error ({attempt + 1}/{attempts}): {last_error}; retrying in {delay}s",
                  flush=True)
            time.sleep(delay)
    raise RuntimeError(f"Wallex API request failed after {attempts} attempts: {last_error}") from last_error


def fetch_markets():
    data = request_json(MARKETS_URL, 60)
    if not data.get("success"):
        raise RuntimeError("Wallex market endpoint returned success=false")
    rows = []
    for symbol, item in (data.get("result", {}).get("symbols") or {}).items():
        if not symbol.endswith("TMN") or symbol[:-3] in EXCLUDED:
            continue
        stats = item.get("stats") or {}
        try:
            price = float(stats.get("lastPrice") or 0)
            volume = float(stats.get("24h_quoteVolume") or 0)
        except (TypeError, ValueError):
            continue
        if price > 0 and volume >= MIN_VOLUME_TMN:
            rows.append((symbol, volume))
    rows.sort(key=lambda x: x[1], reverse=True)
    return rows[:MAX_MARKETS]


def fetch_history(symbol, end_time):
    start_time = end_time - LOOKBACK_DAYS * 86400
    chunk_seconds = 600 * BAR_SECONDS
    step = chunk_seconds - BAR_SECONDS
    by_time = {}
    cursor = start_time
    while cursor < end_time:
        chunk_end = min(cursor + chunk_seconds, end_time)
        params = urllib.parse.urlencode({"symbol": symbol, "resolution": RESOLUTION,
                                         "from": cursor, "to": chunk_end})
        url = HISTORY_URL + "?" + params
        last_error = None
        for attempt in range(2):
            try:
                data = request_json(url, timeout=90, attempts=5)
                if data.get("s") not in ("ok", "no_data", None):
                    raise RuntimeError(str(data.get("errmsg", data.get("s"))))
                if data.get("s") == "ok":
                    for values in zip(data.get("t", []), data.get("o", []),
                                      data.get("h", []), data.get("l", []), data.get("c", [])):
                        stamp, opn, high, low, close = values
                        stamp = int(stamp)
                        opn, high, low, close = map(float, (opn, high, low, close))
                        if min(opn, high, low, close) <= 0 or stamp + BAR_SECONDS > end_time:
                            continue
                        if high < max(opn, low, close) or low > min(opn, high, close):
                            continue
                        by_time[stamp] = {"t": stamp, "o": opn, "h": high, "l": low, "c": close}
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(2 ** (attempt + 1))
        if last_error:
            raise RuntimeError(f"{symbol} history chunk failed: {last_error}")
        cursor = min(cursor + step, end_time)
        time.sleep(0.08)
    bars = [by_time[t] for t in sorted(by_time)]
    if len(bars) < 500:
        raise RuntimeError(f"{symbol}: insufficient 1m candles ({len(bars)})")
    return bars


def make_scan_points(bars):
    """Use only completed, contiguous 15-minute groups; no synthetic candles."""
    points = []
    buckets = {}
    for bar in bars:
        bucket = (bar["t"] // SCAN_SECONDS) * SCAN_SECONDS
        buckets.setdefault(bucket, []).append(bar)
    for stamp, group in sorted(buckets.items()):
        group.sort(key=lambda x: x["t"])
        expected = [stamp + i * BAR_SECONDS for i in range(15)]
        if [x["t"] for x in group] != expected:
            continue
        points.append({"t": stamp + SCAN_SECONDS, "price": group[-1]["c"],
                       "open": group[0]["o"], "high": max(x["h"] for x in group),
                       "low": min(x["l"] for x in group), "close": group[-1]["c"]})
    return points


def ema_series(values, period):
    """Return an EMA aligned to values; None until a full SMA seed exists."""
    out = [None] * len(values)
    if len(values) < period:
        return out
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    alpha = 2.0 / (period + 1)
    previous = seed
    for i in range(period, len(values)):
        previous = values[i] * alpha + previous * (1 - alpha)
        out[i] = previous
    return out


def signal_indices(points):
    """Return legacy, three-observation, and trend-confirmed entry signals."""
    old, new, trend = [], [], []
    point_by_time = {point["t"]: i for i, point in enumerate(points)}
    prices = [point["price"] for point in points]
    ema20 = ema_series(prices, 20)
    ema50 = ema_series(prices, 50)
    for i in range(1, len(points)):
        p, prev = points[i], points[i - 1]
        prior_24h_index = point_by_time.get(p["t"] - 86400)
        if prior_24h_index is None:
            continue
        change = (p["price"] / points[prior_24h_index]["price"] - 1) * 100
        rise = p["price"] / prev["price"] - 1
        if (p["t"] - prev["t"] == SCAN_SECONDS
                and OLD_MIN_CHANGE <= change <= OLD_MAX_CHANGE
                and rise >= OLD_MIN_SCAN_RISE):
            old.append(i)
        if i >= 2:
            a, b = points[i - 2], points[i - 1]
            gaps = (b["t"] - a["t"], p["t"] - b["t"])
            total_rise = p["price"] / a["price"] - 1
            last_rise = p["price"] / b["price"] - 1
            monotonic = a["price"] < b["price"] < p["price"]
            base_ok = (NEW_MIN_CHANGE <= change <= NEW_MAX_CHANGE and monotonic
                       and all(300 <= gap <= 2700 for gap in gaps)
                       and NEW_MIN_RISE <= total_rise <= NEW_MAX_RISE
                       and last_rise <= NEW_MAX_LAST_RISE)
            if base_ok:
                new.append(i)
                # Additional trend-quality gate to reduce counter-trend/choppy entries.
                if (ema20[i] is not None and ema50[i] is not None
                        and ema20[i - 1] is not None
                        and p["price"] > ema20[i] > ema50[i]
                        and ema20[i] > ema20[i - 1]):
                    trend.append(i)
    return old, new, trend


def simulate_market(bars, points, signal_list):
    """Independent per-market signal replay; conservative stop-first OHLC fills."""
    signals = set(signal_list)
    cash = INITIAL_CASH
    position = None
    cooldown_until = -1
    trades = []
    point_by_end = {p["t"]: i for i, p in enumerate(points)}
    pending_entry_at = None
    current_scan_index = -1
    for bar in bars:
        # Fill only on the exact next 1-minute candle; cancel if that candle is missing.
        if pending_entry_at is not None:
            if bar["t"] == pending_entry_at and position is None:
                raw_entry = bar["o"]
                fill = raw_entry * (1 + FEE)
                qty = min(ORDER_TMN, cash) / fill
                if qty > 0:
                    cost = qty * fill
                    cash -= cost
                    position = {"qty": qty, "cost": cost,
                                "stop": raw_entry * (1 - STOP_LOSS),
                                "target": raw_entry * (1 + TAKE_PROFIT)}
            pending_entry_at = None
        # Process open position using each 1-minute OHLC candle. Stop wins ambiguous bars.
        if position:
            reason, raw_exit = None, None
            if bar["l"] <= position["stop"]:
                reason, raw_exit = "STOP", min(position["stop"], bar["o"])
            elif bar["h"] >= position["target"]:
                reason, raw_exit = "TARGET", position["target"]
            if reason:
                proceeds = position["qty"] * raw_exit * (1 - FEE)
                pnl = proceeds - position["cost"]
                cash += proceeds
                trades.append({"pnl": round(pnl, 4), "reason": reason,
                               "return_pct": round(pnl / position["cost"] * 100, 4)})
                position = None
                cooldown_until = current_scan_index + COOLDOWN_SCANS
        # Signals become known only at the end of a complete 15-minute candle.
        completed = bar["t"] + BAR_SECONDS
        scan_index = point_by_end.get(completed)
        if scan_index is not None:
            current_scan_index = scan_index
            if scan_index in signals and position is None and scan_index > cooldown_until:
                pending_entry_at = completed
    if position:
        last = bars[-1]["c"]
        proceeds = position["qty"] * last * (1 - FEE)
        pnl = proceeds - position["cost"]
        cash += proceeds
        trades.append({"pnl": round(pnl, 4), "reason": "END_OF_TEST",
                       "return_pct": round(pnl / position["cost"] * 100, 4)})
    wins = [x["pnl"] for x in trades if x["pnl"] > 0]
    losses = [-x["pnl"] for x in trades if x["pnl"] < 0]
    gross_profit = sum(wins)
    gross_loss = sum(losses)
    return {"trades": len(trades), "wins": len(wins),
            "win_rate_pct": round(len(wins) / len(trades) * 100, 2) if trades else 0,
            "gross_profit_tmn": round(gross_profit, 2),
            "gross_loss_tmn": round(gross_loss, 2),
            "net_pnl_tmn": round(sum(x["pnl"] for x in trades), 2),
            "return_on_allocated_cash_pct": round((cash / INITIAL_CASH - 1) * 100, 3),
            "profit_factor": round(sum(wins) / sum(losses), 3) if losses else (None if not trades else "infinite"),
            "max_single_trade_loss_pct": min((x["return_pct"] for x in trades), default=0),
            "exit_reasons": {reason: sum(1 for x in trades if x["reason"] == reason)
                             for reason in ("STOP", "TARGET", "END_OF_TEST")}}


def summarize(rows):
    total_trades = sum(x["trades"] for x in rows)
    total_wins = sum(x["wins"] for x in rows)
    gross_profit = sum(x["gross_profit_tmn"] for x in rows)
    gross_loss = sum(x["gross_loss_tmn"] for x in rows)
    exit_reasons = {"STOP": 0, "TARGET": 0, "END_OF_TEST": 0}
    for row in rows:
        for reason, count in row["exit_reasons"].items():
            exit_reasons[reason] += count
    return {"markets": len(rows), "trades": total_trades,
            "wins": total_wins, "losses": total_trades - total_wins,
            "win_rate_pct": round(total_wins / total_trades * 100, 2) if total_trades else 0,
            "gross_profit_tmn": round(gross_profit, 2),
            "gross_loss_tmn": round(gross_loss, 2),
            "profit_factor": round(gross_profit / gross_loss, 3) if gross_loss else None,
            "net_pnl_tmn": round(sum(x["net_pnl_tmn"] for x in rows), 2),
            "exit_reasons": exit_reasons,
            "market_level_results": rows}


def main():
    end_time = int(time.time()) // BAR_SECONDS * BAR_SECONDS
    selected = fetch_markets()
    if len(selected) < 10:
        raise RuntimeError(f"Only {len(selected)} liquid TMN markets; minimum 10 required")
    old_rows, new_rows, trend_rows, diagnostics = [], [], [], []
    for index, (symbol, volume) in enumerate(selected, 1):
        print(f"REPLAY {index}/{len(selected)} {symbol}", flush=True)
        bars = fetch_history(symbol, end_time)
        points = make_scan_points(bars)
        old_signals, new_signals, trend_signals = signal_indices(points)
        old_result = simulate_market(bars, points, old_signals)
        new_result = simulate_market(bars, points, new_signals)
        trend_result = simulate_market(bars, points, trend_signals)
        old_rows.append({"symbol": symbol, "quote_volume_tmn": volume, **old_result})
        new_rows.append({"symbol": symbol, "quote_volume_tmn": volume, **new_result})
        trend_rows.append({"symbol": symbol, "quote_volume_tmn": volume, **trend_result})
        diagnostics.append({"symbol": symbol, "one_minute_bars": len(bars),
                            "complete_15m_scans": len(points),
                            "old_signals": len(old_signals), "new_signals": len(new_signals),
                            "trend_signals": len(trend_signals)})
    old_summary, new_summary = summarize(old_rows), summarize(new_rows)
    trend_summary = summarize(trend_rows)
    report = {
        "version": 3, "generated_utc": datetime.now(timezone.utc).isoformat(),
        "status": "RESEARCH_ONLY_NOT_QUALIFIED",
        "period_days": LOOKBACK_DAYS, "markets_requested": len(selected),
        "old_filter": {"logic": "24h change 0.5%-8%; one-scan rise >=0.15%",
                       "summary": old_summary},
        "new_filter": {"logic": "24h change 0.2%-5%; 3 monotonic 15m observations; total rise 0.1%-1%; last rise <=0.5%",
                       "summary": new_summary},
        "trend_confirmed_filter": {"logic": "new_filter plus close > EMA20 > EMA50 and rising EMA20; EMA values use only prior/current completed 15m closes",
                                  "summary": trend_summary},
        "diagnostics": diagnostics,
        "methodology": {
            "source_candles": "1-minute public OHLC candles from Wallex UDF history (resolution=1)",
            "signal_scans": "Only complete, contiguous UTC-aligned groups of 15 one-minute candles; signal is known at the 15-minute group close",
            "momentum_24h": "Requires an exact UTC scan timestamp 86,400 seconds earlier; skip the signal if that anchor is missing",
            "execution": "Paper entry at the open of the exact next 1-minute candle after the completed signal scan, with 0.1% entry fee",
            "entry_gap_policy": "Cancel a pending entry if the exact next 1-minute candle is missing; never fill on a later candle",
            "exit": "1.5% stop / 2% target checked against each 1-minute OHLC candle; stop-first if both levels are touched; 0.1% exit fee",
            "sizing": "25,000 TMN notional per independent market replay; not a shared portfolio simulation",
            "selection": "top 20 currently liquid TMN markets; survivorship bias remains",
            "limitations": ["Current-market selection excludes delisted/unavailable markets.",
                            "Independent per-market replays do not model V4's single shared position slot.",
                            "OHLC cannot reproduce exact order-book fills, spreads, or scan-time price snapshots.",
                            "Historical 24h change is approximated from 15m close 24 hours earlier."]
        },
        "execution": {"real_trading": False, "orders": False, "paper_state_modified": False,
                      "risk_lock_modified": False, "withdrawals": False}
    }
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps({"status": report["status"], "old": old_summary,
                      "new": new_summary, "trend_confirmed": trend_summary,
                      "execution": report["execution"]},
                     ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
