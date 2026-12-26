import json
import time
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

# WALLEX AUTO TRADER V7 - PAPER ONLY
# No private API, no order endpoint, no real trading.

API_URL = "https://api.wallex.ir/v1/markets"
STATE_FILE = Path("auto_trader_v7_state.json")
SOURCE_STATE = Path("auto_trader_v6_state.json")

INITIAL_TMN = 1_500_000.0
MAX_ORDER_TMN = 75_000.0
MIN_ORDER_TMN = 50_000.0
MAX_POSITIONS = 1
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
MAX_NEW_BUYS_PER_SCAN = 1
HISTORY_LENGTH = 4
CANDLE_RESOLUTION = "60"  # Wallex documented reliable hourly OHLC candles.
CANDLE_LOOKBACK_SECONDS = 8 * 60 * 60
CANDLE_REQUEST_PAUSE_SECONDS = 0.05
EXCLUDED = {"USDT", "USDC", "DAI", "EUR", "TRY"}


def now():
    return datetime.now(timezone.utc)


def today():
    return now().date().isoformat()


def fetch_markets():
    request = urllib.request.Request(
        API_URL,
        headers={"User-Agent": "Wallex-Paper-Trader-V7",
                 "Accept": "application/json", "Connection": "close"},
        method="GET"
    )
    last_error = None
    for attempt in range(1, 4):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.loads(response.read().decode("utf-8"))
            if not data.get("success"):
                raise RuntimeError("Wallex public market request failed")
            symbols = data.get("result", {}).get("symbols", {})
            if not isinstance(symbols, dict) or not symbols:
                raise RuntimeError("No market symbols returned")
            return symbols
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            print(f"CONNECTION RETRY {attempt}/3: {exc}")
            if attempt < 3:
                time.sleep(5 * attempt)
    raise RuntimeError(f"Market endpoint unavailable: {last_error}")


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
            parsed[symbol] = {"symbol": symbol, "price": price,
                              "change": change, "volume": volume}
    return parsed


def migrate_state():
    if STATE_FILE.exists():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if state.get("version") != 7:
            raise RuntimeError("V7 state version mismatch; refusing to overwrite")
        return state

    if SOURCE_STATE.exists():
        old = json.loads(SOURCE_STATE.read_text(encoding="utf-8"))
        if old.get("version") != 6:
            raise RuntimeError("Source state is not V6; refusing migration")
        state = {
            "version": 7,
            "initial_tmn": float(old.get("initial_tmn", INITIAL_TMN)),
            "cash_tmn": float(old["cash_tmn"]),
            "positions": old.get("positions", {}),
            "trade_history": old.get("trade_history", []),
            "cooldowns": old.get("cooldowns", {}),
            "price_history": {},
            "scan_number": int(old.get("scan_number", 0)),
            "risk_lock": True,
            "daily_date": old.get("daily_date", today()),
            "daily_start_tmn": float(old.get("daily_start_tmn", old["cash_tmn"])),
            "migration_note": "Migrated from V6; risk lock intentionally forced ON."
        }
        # Preserve any existing V6 lock and force V7 locked pending manual review.
        state["risk_lock"] = True
        return state

    raise RuntimeError("Neither V7 state nor V6 source state exists")


def save_state(state):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def entry_fill(price):
    return price * (1 + PAPER_SLIPPAGE)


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
    """Fetch completed hourly OHLC candles from Wallex public UDF history."""
    end_ts = int(time.time())
    start_ts = end_ts - CANDLE_LOOKBACK_SECONDS
    query = urllib.parse.urlencode({
        "symbol": symbol,
        "resolution": CANDLE_RESOLUTION,
        "from": start_ts,
        "to": end_ts
    })
    url = "https://api.wallex.ir/v1/udf/history?" + query
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Wallex-Paper-Trader-V7",
                 "Accept": "application/json", "Connection": "close"},
        method="GET"
    )
    last_error = None
    for attempt in range(1, 3):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.loads(response.read().decode("utf-8"))
            if data.get("s") != "ok":
                return []
            times = data.get("t") or []
            closes = data.get("c") or []
            candles = []
            for stamp, close in zip(times, closes):
                stamp = int(stamp)
                # Ignore the still-forming candle; only completed hourly bars count.
                if stamp + 3600 <= end_ts:
                    value = float(close)
                    if value > 0:
                        candles.append({"time": stamp, "close": value})
            candles.sort(key=lambda item: item["time"])
            return candles[-HISTORY_LENGTH:]
        except (urllib.error.URLError, TimeoutError, OSError, ValueError,
                TypeError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(1)
    print(f"CANDLE HISTORY ERROR {symbol}: {last_error}")
    return []


def fetch_candidate_histories(markets):
    """Only request candles for markets passing inexpensive ticker filters."""
    histories = {}
    checked = 0
    for symbol, market in markets.items():
        if market["volume"] < MIN_VOLUME_TMN:
            continue
        if not MIN_24H_CHANGE <= market["change"] <= MAX_24H_CHANGE:
            continue
        histories[symbol] = fetch_candle_history(symbol)
        checked += 1
        time.sleep(CANDLE_REQUEST_PAUSE_SECONDS)
    print("HOURLY CANDLE MARKETS CHECKED:", checked)
    return histories


def candidate_reasons(market, candles, cooldown_until, scan_number):
    reasons = []
    if market["volume"] < MIN_VOLUME_TMN:
        reasons.append("LOW_VOLUME")
    if not MIN_24H_CHANGE <= market["change"] <= MAX_24H_CHANGE:
        reasons.append("24H_CHANGE_OUT_OF_RANGE")
    if len(candles) < HISTORY_LENGTH:
        reasons.append("INSUFFICIENT_COMPLETED_HOURLY_CANDLES")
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
    print("WALLEX AUTO TRADER V7")
    print("PAPER ONLY - NO REAL ORDERS")
    print("=" * 54)

    state = migrate_state()
    # Hard safety invariant: V7 inherits the drawdown lock and cannot unlock itself.
    state["risk_lock"] = True if state.get("migration_note") else bool(state.get("risk_lock", False))

    raw = fetch_markets()
    markets = parse_markets(raw)
    prices = {s: m["price"] for s, m in markets.items()}
    if not markets:
        raise RuntimeError("No valid TMN markets; state not saved")

    missing = [s for s in state["positions"] if s not in prices]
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

    # Manage inherited paper positions even while new entries are locked.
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

    # Use actual completed hourly OHLC candles, not repeated live-price snapshots.
    candle_history = fetch_candidate_histories(markets)
    counts = {}
    eligible = []
    for symbol, market in markets.items():
        candles = candle_history.get(symbol, [])
        reasons = candidate_reasons(
            market, candles,
            state.get("cooldowns", {}).get(symbol), state["scan_number"]
        )
        for reason in reasons:
            counts[reason] = counts.get(reason, 0) + 1
        if not reasons:
            market["scan_rise"] = market["price"] / candles[-1]["close"] - 1
            eligible.append(market)

    eligible.sort(key=lambda m: (m["volume"], -abs(m["change"] - 2.5)), reverse=True)

    print("CASH:", round(state["cash_tmn"], 2))
    print("OPEN POSITIONS:", len(state["positions"]))
    print("EQUITY:", round(current_equity, 2))
    print("DAILY LOSS:", round(daily_loss, 2))
    print("TOTAL DRAWDOWN:", round(drawdown, 2))
    history_ready = sum(
        1 for candles in candle_history.values()
        if len(candles) >= HISTORY_LENGTH
    )
    print("MARKETS WITH CONFIRMED COMPLETED HOURLY CANDLES:",
          history_ready, "/", len(candle_history))
    print("CANDLE SOURCE: Wallex public OHLC history; resolution:",
          CANDLE_RESOLUTION, "minutes; completed candles only")
    print("ENTRY CANDIDATES:", len(eligible))
    print("REJECTION COUNTS (OVERLAPPING):",
          json.dumps(counts, ensure_ascii=False, sort_keys=True))

    if state.get("risk_lock"):
        print("RISK LOCK ACTIVE - ENTRIES DISABLED; MANUAL REVIEW REQUIRED")
    elif daily_loss >= MAX_DAILY_LOSS_TMN:
        print("DAILY LOSS LIMIT - ENTRIES DISABLED")
    elif drawdown >= MAX_TOTAL_DRAWDOWN_TMN:
        print("MAX DRAWDOWN - ENTRIES DISABLED")
    else:
        # Entry engine is available only after a deliberate manual risk-lock reset.
        buys = 0
        for market in eligible:
            if len(state["positions"]) >= MAX_POSITIONS or buys >= MAX_NEW_BUYS_PER_SCAN:
                break
            symbol = market["symbol"]
            amount = min(MAX_ORDER_TMN, state["cash_tmn"])
            if amount < MIN_ORDER_TMN:
                break
            fill = entry_fill(market["price"])
            fee = amount * PAPER_FEE
            quantity = (amount - fee) / fill
            state["cash_tmn"] -= amount
            state["positions"][symbol] = {
                "buy_price": fill, "market_price_at_entry": market["price"],
                "quantity": quantity, "cost_tmn": amount,
                "entry_fee_tmn": round(fee, 2),
                "entry_slippage_rate": PAPER_SLIPPAGE,
                "quote": "TMN", "time": now().isoformat()
            }
            state["trade_history"].append({
                "symbol": symbol, "action": "PAPER_BUY",
                "market_price": market["price"], "simulated_fill_price": fill,
                "quantity": quantity, "cost_tmn": amount,
                "entry_fee_tmn": round(fee, 2),
                "entry_slippage_rate": PAPER_SLIPPAGE,
                "time": now().isoformat()
            })
            buys += 1
            print(f"PAPER BUY {symbol}: COST {amount:.2f} TMN; FEE {fee:.2f}")
        if buys == 0:
            print("NO ENTRY: no candidate passed all V7 filters")

    current_equity = equity(state, prices)
    daily_loss = max(0, state["daily_start_tmn"] - current_equity)
    drawdown = max(0, state["initial_tmn"] - current_equity)

    sells = [t for t in state["trade_history"] if t.get("action") == "PAPER_SELL"]
    wins = [t for t in sells if float(t.get("profit_tmn", 0)) > 0]
    losses = [t for t in sells if float(t.get("profit_tmn", 0)) < 0]
    print("--------------------------------")
    print("FINAL CASH:", round(state["cash_tmn"], 2))
    print("FINAL POSITIONS:", len(state["positions"]))
    print("FINAL EQUITY:", round(current_equity, 2))
    print("FINAL DAILY LOSS:", round(daily_loss, 2))
    print("FINAL TOTAL DRAWDOWN:", round(drawdown, 2))
    print("CLOSED PAPER TRADES:", len(sells))
    print("WIN / LOSS:", len(wins), "/", len(losses))
    print("RISK LOCK:", state.get("risk_lock"))
    print("MAX ORDER:", MAX_ORDER_TMN)
    print("MAX POSITIONS:", MAX_POSITIONS)
    print("MAX DAILY LOSS:", MAX_DAILY_LOSS_TMN)
    print("ENTRY PAUSE DRAWDOWN:", ENTRY_PAUSE_DRAWDOWN_TMN)
    print("MAX TOTAL DRAWDOWN:", MAX_TOTAL_DRAWDOWN_TMN)
    print("FEE PER SIDE:", PAPER_FEE)
    print("SLIPPAGE PER SIDE:", PAPER_SLIPPAGE)
    print("REAL TRADING: DISABLED")
    print("WITHDRAWALS: NOT USED")
    print("TIME:", now().isoformat())
    save_state(state)
    print("V7 STATE SAVED")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("ERROR:", str(exc))
        raise
