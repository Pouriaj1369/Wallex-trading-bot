import json
import time
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

# WALLEX AUTO TRADER V8 - DIAGNOSTIC / PAPER ONLY
# Public market data only. No private API, no order endpoint, no real trading.
# Entries are deliberately disabled while the V7 losses and candle coverage
# are being investigated.

API_URL = "https://api.wallex.ir/v1/markets"
CANDLE_URL = "https://api.wallex.ir/v1/udf/history"
STATE_FILE = Path("auto_trader_v8_state.json")
SOURCE_STATE = Path("auto_trader_v7_state.json")

INITIAL_TMN = 1_500_000.0
MAX_DAILY_LOSS_TMN = 20_000.0
ENTRY_PAUSE_DRAWDOWN_TMN = 45_000.0
MAX_TOTAL_DRAWDOWN_TMN = 75_000.0
PAPER_FEE = 0.003
PAPER_SLIPPAGE = 0.002
STOP_LOSS = 0.015
TAKE_PROFIT = 0.025
MIN_VOLUME_TMN = 1_000_000_000.0
MIN_24H_CHANGE = 1.0
MAX_24H_CHANGE = 4.0
MIN_SCAN_RISE = 0.004
MAX_SCAN_RISE = 0.010
COOLDOWN_SCANS = 6
HISTORY_LENGTH = 4
CANDLE_RESOLUTION = "60"
CANDLE_LOOKBACK_SECONDS = 24 * 60 * 60
CANDLE_REQUEST_PAUSE_SECONDS = 0.05
CANDLE_TIMEOUT_SECONDS = 15
PAPER_ENTRIES_ENABLED = False
EXCLUDED = {"USDT", "USDC", "DAI", "EUR", "TRY"}


def now():
    return datetime.now(timezone.utc)


def today():
    return now().date().isoformat()


def fetch_markets():
    """Fetch public market data with bounded retries for transient Wallex failures."""
    request = urllib.request.Request(
        API_URL,
        headers={"User-Agent": "Wallex-Paper-Trader-V8",
                 "Accept": "application/json", "Connection": "close"},
        method="GET"
    )
    max_attempts = 5
    timeout_seconds = 90
    retryable_http_codes = {408, 425, 429, 500, 502, 503, 504}
    last_error = None

    for attempt in range(1, max_attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                data = json.loads(response.read().decode("utf-8"))
            if not data.get("success"):
                raise RuntimeError("Wallex public market request failed")
            symbols = data.get("result", {}).get("symbols", {})
            if not isinstance(symbols, dict) or not symbols:
                raise RuntimeError("No market symbols returned")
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
    parsed = {}
    for symbol, item in raw.items():
        if not symbol.endswith("TMN"):
            continue
        base = symbol[:-3]
        if not base or base in EXCLUDED:
            continue
        stats = item.get("stats") or {}
        try:
            price = float(stats.get("lastPrice") or 0)
            change = float(stats.get("24h_ch") or 0)
            volume = float(stats.get("24h_quoteVolume") or 0)
        except (TypeError, ValueError):
            continue
        if price > 0 and volume >= 0:
            parsed[symbol] = {
                "symbol": symbol, "price": price,
                "change": change, "volume": volume
            }
    return parsed


def load_state():
    if STATE_FILE.exists():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if state.get("version") != 8:
            raise RuntimeError("V8 state version mismatch; refusing to overwrite")
        return state

    if not SOURCE_STATE.exists():
        raise RuntimeError("V7 source state is missing; refusing fresh capital reset")

    old = json.loads(SOURCE_STATE.read_text(encoding="utf-8"))
    if old.get("version") != 7:
        raise RuntimeError("Source state is not V7; refusing migration")

    # Preserve the exact V7 paper ledger and all risk restrictions.
    state = {
        "version": 8,
        "initial_tmn": float(old.get("initial_tmn", INITIAL_TMN)),
        "cash_tmn": float(old["cash_tmn"]),
        "positions": old.get("positions", {}),
        "trade_history": old.get("trade_history", []),
        "cooldowns": old.get("cooldowns", {}),
        "scan_number": int(old.get("scan_number", 0)),
        "risk_lock": True,
        "daily_date": old.get("daily_date", today()),
        "daily_start_tmn": float(old.get("daily_start_tmn", old["cash_tmn"])),
        "migration_note": "Migrated from V7; risk lock retained; entries disabled."
    }
    return state


def save_state(state):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def exit_fill(price):
    return price * (1 - PAPER_SLIPPAGE)


def liquidation_value(position, price):
    gross = position["quantity"] * exit_fill(price)
    return gross * (1 - PAPER_FEE)


def equity(state, prices):
    total = state["cash_tmn"]
    for symbol, position in state["positions"].items():
        if symbol not in prices:
            raise RuntimeError(f"Missing price for open position {symbol}; no state saved")
        total += liquidation_value(position, prices[symbol])
    return total


def close_position(state, symbol, price, reason):
    pos = state["positions"][symbol]
    fill = exit_fill(price)
    gross = pos["quantity"] * fill
    fee = gross * PAPER_FEE
    proceeds = gross - fee
    pnl = proceeds - pos["cost_tmn"]
    state["cash_tmn"] += proceeds
    state["trade_history"].append({
        "symbol": symbol, "action": "PAPER_SELL",
        "market_price": price, "simulated_fill_price": fill,
        "proceeds_tmn": round(proceeds, 2),
        "profit_tmn": round(pnl, 2),
        "net_percent": round(pnl / pos["cost_tmn"] * 100, 3),
        "entry_fee_tmn": pos.get("entry_fee_tmn", 0),
        "exit_fee_tmn": round(fee, 2),
        "reason": reason, "time": now().isoformat()
    })
    del state["positions"][symbol]
    state["cooldowns"][symbol] = state["scan_number"] + COOLDOWN_SCANS
    print(f"PAPER SELL {symbol}: NET {pnl:.2f} TMN ({pnl / pos['cost_tmn'] * 100:.2f}%) {reason}")


def fetch_candle_history(symbol):
    """Return a structured result so no-data, API errors and short history differ."""
    end_ts = int(time.time())
    query = urllib.parse.urlencode({
        "symbol": symbol,
        "resolution": CANDLE_RESOLUTION,
        "from": end_ts - CANDLE_LOOKBACK_SECONDS,
        "to": end_ts
    })
    request = urllib.request.Request(
        CANDLE_URL + "?" + query,
        headers={"User-Agent": "Wallex-Paper-Trader-V8",
                 "Accept": "application/json", "Connection": "close"},
        method="GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=CANDLE_TIMEOUT_SECONDS) as response:
            data = json.loads(response.read().decode("utf-8"))
        status = data.get("s")
        if status != "ok":
            return {"status": str(status or "MISSING_STATUS").upper(),
                    "candles": [], "message": str(data.get("errmsg", ""))[:180]}
        times = data.get("t") or []
        closes = data.get("c") or []
        candles = []
        for stamp, close in zip(times, closes):
            stamp = int(stamp)
            # Wallex UDF t[] is the candle start; exclude the still-forming bar.
            if stamp + 3600 <= end_ts:
                value = float(close)
                if value > 0:
                    candles.append({"time": stamp, "close": value})
        candles.sort(key=lambda item: item["time"])
        candles = candles[-HISTORY_LENGTH:]
        if len(candles) < HISTORY_LENGTH:
            return {"status": "INSUFFICIENT_COMPLETED_CANDLES",
                    "candles": candles, "message": ""}
        return {"status": "OK", "candles": candles, "message": ""}
    except urllib.error.HTTPError as exc:
        return {"status": "HTTP_ERROR", "candles": [],
                "message": f"HTTP {exc.code}"}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"status": "NETWORK_ERROR", "candles": [],
                "message": str(exc)[:180]}
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        return {"status": "INVALID_RESPONSE", "candles": [],
                "message": str(exc)[:180]}


def fetch_all_histories(markets):
    """Check every parsed TMN market; report actual request coverage separately."""
    histories = {}
    status_counts = {}
    for index, (symbol, market) in enumerate(markets.items(), start=1):
        result = fetch_candle_history(symbol)
        histories[symbol] = result
        status_counts[result["status"]] = status_counts.get(result["status"], 0) + 1
        if result["status"] not in ("OK", "INSUFFICIENT_COMPLETED_CANDLES"):
            print(f"CANDLE {symbol}: {result['status']} {result['message']}")
        if index < len(markets):
            time.sleep(CANDLE_REQUEST_PAUSE_SECONDS)
    print("HOURLY CANDLE REQUESTS COMPLETED:", len(histories), "/", len(markets))
    return histories, status_counts


def candidate_reasons(market, candle_result, cooldown_until, scan_number):
    reasons = []
    candles = candle_result["candles"]
    if market["volume"] < MIN_VOLUME_TMN:
        reasons.append("LOW_VOLUME")
    if not MIN_24H_CHANGE <= market["change"] <= MAX_24H_CHANGE:
        reasons.append("24H_CHANGE_OUT_OF_RANGE")
    if candle_result["status"] != "OK":
        reasons.append(candle_result["status"])
    else:
        closes = [item["close"] for item in candles]
        if not all(closes[i] > closes[i - 1] for i in range(1, len(closes))):
            reasons.append("HOURLY_TREND_NOT_CONFIRMED")
        rise = market["price"] / closes[-1] - 1 if closes[-1] else -1
        if not MIN_SCAN_RISE <= rise <= MAX_SCAN_RISE:
            reasons.append("MOVE_FROM_LAST_HOURLY_CLOSE_OUT_OF_RANGE")
    if cooldown_until is not None and scan_number <= cooldown_until:
        reasons.append("COOLDOWN")
    return reasons


def main():
    print("=" * 54)
    print("WALLEX AUTO TRADER V8")
    print("DIAGNOSTIC PAPER ONLY - NO REAL ORDERS")
    print("=" * 54)

    state = load_state()
    # Never clear a migrated risk lock automatically.
    state["risk_lock"] = bool(state.get("risk_lock", True))

    raw = fetch_markets()
    markets = parse_markets(raw)
    prices = {symbol: market["price"] for symbol, market in markets.items()}
    if not markets:
        raise RuntimeError("No valid TMN markets; state not saved")

    missing = [symbol for symbol in state["positions"] if symbol not in prices]
    if missing:
        raise RuntimeError("Missing open-position prices: " + ", ".join(missing))

    state["scan_number"] += 1
    print("TOTAL MARKETS:", len(raw))
    print("TMN MARKETS READ:", len(markets))
    print("SCAN:", state["scan_number"])

    if state.get("daily_date") != today():
        state["daily_date"] = today()
        state["daily_start_tmn"] = equity(state, prices)
        print("NEW UTC DAY: DAILY BASELINE RESET")

    for symbol in list(state["positions"]):
        pos = state["positions"][symbol]
        net_return = liquidation_value(pos, prices[symbol]) / pos["cost_tmn"] - 1
        if net_return <= -STOP_LOSS:
            close_position(state, symbol, prices[symbol], "STOP_LOSS")
        elif net_return >= TAKE_PROFIT:
            close_position(state, symbol, prices[symbol], "TAKE_PROFIT")

    current_equity = equity(state, prices)
    daily_loss = max(0, state["daily_start_tmn"] - current_equity)
    drawdown = max(0, state["initial_tmn"] - current_equity)
    if drawdown >= ENTRY_PAUSE_DRAWDOWN_TMN:
        state["risk_lock"] = True

    histories, status_counts = fetch_all_histories(markets)
    rejection_counts = {}
    eligible = []
    for symbol, market in markets.items():
        reasons = candidate_reasons(
            market, histories[symbol],
            state.get("cooldowns", {}).get(symbol), state["scan_number"]
        )
        for reason in reasons:
            rejection_counts[reason] = rejection_counts.get(reason, 0) + 1
        if not reasons:
            eligible.append(symbol)

    sells = [t for t in state["trade_history"] if t.get("action") == "PAPER_SELL"]
    wins = [t for t in sells if float(t.get("profit_tmn", 0)) > 0]
    losses = [t for t in sells if float(t.get("profit_tmn", 0)) < 0]
    net_realized = sum(float(t.get("profit_tmn", 0)) for t in sells)

    print("CASH:", round(state["cash_tmn"], 2))
    print("OPEN POSITIONS:", len(state["positions"]))
    print("EQUITY:", round(current_equity, 2))
    print("DAILY LOSS:", round(daily_loss, 2))
    print("TOTAL DRAWDOWN:", round(drawdown, 2))
    print("CANDLE SOURCE: Wallex public UDF OHLC history; resolution: 60 minutes")
    print("CANDLE STATUS COUNTS:", json.dumps(status_counts, sort_keys=True))
    print("MARKETS WITH 4 COMPLETED HOURLY CANDLES:",
          status_counts.get("OK", 0), "/", len(markets))
    print("ENTRY CANDIDATES PASSING ALL FILTERS:", len(eligible))
    print("REJECTION COUNTS (OVERLAPPING):",
          json.dumps(rejection_counts, sort_keys=True))
    print("CLOSED PAPER TRADES:", len(sells))
    print("WIN / LOSS:", len(wins), "/", len(losses))
    print("WIN RATE PCT:", round(100 * len(wins) / len(sells), 2) if sells else 0)
    print("REALIZED PAPER PNL TMN:", round(net_realized, 2))
    print("RISK LOCK:", state.get("risk_lock"))
    print("PAPER ENTRIES ENABLED:", PAPER_ENTRIES_ENABLED)
    print("REAL TRADING: DISABLED")
    print("WITHDRAWALS: NOT USED")
    print("NOTE: V8 is diagnostic only; it will not open new paper positions.")

    state["last_candle_status_counts"] = status_counts
    state["last_rejection_counts"] = rejection_counts
    state["last_scan_time"] = now().isoformat()
    save_state(state)
    print("V8 STATE SAVED")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("ERROR:", str(exc))
        raise
