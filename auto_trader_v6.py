
import json
import urllib.request
import time
import urllib.error
from pathlib import Path
from datetime import datetime, timezone

# ==========================================
# WALLEX AUTO TRADER V6
# PAPER ONLY - NO REAL ORDERS
# ==========================================

API_URL = "https://api.wallex.ir/v1/markets"
STATE_FILE = Path("auto_trader_v6_state.json")

INITIAL_TMN = 1_500_000.0

MAX_ORDER_TMN = 100_000.0
MAX_POSITIONS = 1
MAX_NEW_BUYS_PER_SCAN = 1  # Allow at most one new PAPER entry per 5-minute scan
MAX_DAILY_LOSS_TMN = 20_000.0
# Latch a paper-trading lock after a 3% cumulative drawdown.
# It stays locked until a deliberate manual reset in the state file.
ENTRY_PAUSE_DRAWDOWN_TMN = 45_000.0
MAX_TOTAL_DRAWDOWN_TMN = 75_000.0

# Assumptions for paper simulation
PAPER_FEE = 0.003
PAPER_SLIPPAGE = 0.002

STOP_LOSS = 0.015
TAKE_PROFIT = 0.02

MIN_ORDER_TMN = 50_000.0
MIN_VOLUME_TMN = 1_000_000_000.0

MIN_24H_CHANGE = 1.0
MAX_24H_CHANGE = 4.0
MIN_SCAN_RISE = 0.004
# Avoid chasing sharp one-scan pumps (prices are sampled every workflow run).
MAX_SCAN_RISE = 0.01

COOLDOWN_SCANS = 4

EXCLUDED = {"USDT", "USDC", "DAI", "EUR", "TRY"}


def now():
    return datetime.now(timezone.utc)


def today():
    return now().date().isoformat()


def new_state():
    return {
        "version": 6,
        "initial_tmn": INITIAL_TMN,
        "cash_tmn": INITIAL_TMN,
        "positions": {},
        "trade_history": [],
        "cooldowns": {},
        "previous_prices": {},
        "scan_number": 0,
        "risk_lock": False,
        "daily_date": today(),
        "daily_start_tmn": INITIAL_TMN
    }


def load_state():
    if not STATE_FILE.exists():
        return new_state()

    with STATE_FILE.open("r", encoding="utf-8") as f:
        state = json.load(f)

    if state.get("version") != 6:
        raise RuntimeError(
            "Invalid V6 state. V5/V4/V3 states must not be reused."
        )

    required = {
        "cash_tmn", "positions", "trade_history",
        "cooldowns", "previous_prices",
        "scan_number", "daily_date", "daily_start_tmn"
    }

    if not required.issubset(state):
        raise RuntimeError("V6 state is incomplete.")

    # Backward-compatible safety latch for existing V6 state files.
    state.setdefault("risk_lock", False)
    return state


def save_state(state):
    temp = STATE_FILE.with_suffix(".tmp")

    with temp.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

    temp.replace(STATE_FILE)


def get_markets():
    request = urllib.request.Request(
        API_URL,
        headers={
            "User-Agent": "Wallex-Paper-Trader-V6",
            "Accept": "application/json",
            "Connection": "close"
        },
        method="GET"
    )

    # Public market endpoint can occasionally have a slow TLS handshake.
    # Retry transient network failures without touching the paper state.
    last_error = None

    for attempt in range(1, 4):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.loads(response.read().decode("utf-8"))

            if not data.get("success"):
                raise RuntimeError("Wallex market request failed.")

            symbols = data.get("result", {}).get("symbols", {})

            if not isinstance(symbols, dict) or not symbols:
                raise RuntimeError("Market data unavailable.")

            return symbols

        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last_error = error
            print(
                f"WALLEX CONNECTION ATTEMPT {attempt}/3 FAILED: {error}"
            )
            if attempt < 3:
                delay = 5 * attempt
                print(f"RETRYING IN {delay} SECONDS...")
                time.sleep(delay)

    raise RuntimeError(
        f"Wallex market endpoint unavailable after 3 attempts: {last_error}"
    )


def parse_market(symbol, item):
    if not symbol.endswith("TMN"):
        return None

    base = symbol[:-3]

    if not base or base in EXCLUDED:
        return None

    stats = item.get("stats") or {}

    try:
        price = float(stats.get("lastPrice") or 0)
        change = float(stats.get("24h_ch") or 0)
        volume = float(stats.get("24h_quoteVolume") or 0)
    except (TypeError, ValueError):
        return None

    if price <= 0 or volume < 0:
        return None

    return {
        "symbol": symbol,
        "price": price,
        "change": change,
        "volume": volume
    }


def entry_fill_price(market_price):
    return market_price * (1 + PAPER_SLIPPAGE)


def exit_fill_price(market_price):
    return market_price * (1 - PAPER_SLIPPAGE)


def liquidation_value(position, market_price):
    fill = exit_fill_price(market_price)
    gross = position["quantity"] * fill
    return gross * (1 - PAPER_FEE)


def equity_tmn(state, prices):
    total = state["cash_tmn"]

    for symbol, position in state["positions"].items():
        if symbol not in prices:
            raise RuntimeError(
                f"Missing price for open position: {symbol}. "
                "Trading paused; state not saved."
            )

        total += liquidation_value(position, prices[symbol])

    return total


def reset_daily(state, prices):
    if state.get("daily_date") != today():
        state["daily_date"] = today()
        state["daily_start_tmn"] = equity_tmn(state, prices)
        print("NEW UTC DAY: DAILY BASELINE RESET")


def close_position(state, symbol, market_price, reason):
    position = state["positions"][symbol]

    fill = exit_fill_price(market_price)
    gross = position["quantity"] * fill
    exit_fee = gross * PAPER_FEE
    proceeds = gross - exit_fee

    profit = proceeds - position["cost_tmn"]
    net_percent = profit / position["cost_tmn"] * 100

    state["cash_tmn"] += proceeds

    state["trade_history"].append({
        "symbol": symbol,
        "action": "PAPER_SELL",
        "market_price": market_price,
        "simulated_fill_price": fill,
        "proceeds_tmn": round(proceeds, 2),
        "profit_tmn": round(profit, 2),
        "net_percent": round(net_percent, 3),
        "entry_fee_tmn": position["entry_fee_tmn"],
        "exit_fee_tmn": round(exit_fee, 2),
        "exit_slippage_rate": PAPER_SLIPPAGE,
        "reason": reason,
        "time": now().isoformat()
    })

    del state["positions"][symbol]

    state["cooldowns"][symbol] = (
        state["scan_number"] + COOLDOWN_SCANS
    )

    print(
        f"PAPER SELL: {symbol} | "
        f"NET: {profit:.2f} TMN | "
        f"RETURN: {net_percent:.2f}% | "
        f"REASON: {reason}"
    )


def main():
    print("=" * 50)
    print("WALLEX AUTO TRADER V6")
    print("PAPER ONLY - NO REAL ORDERS")
    print("=" * 50)

    state = load_state()
    markets = get_markets()

    parsed = {}
    prices = {}

    for symbol, item in markets.items():
        market = parse_market(symbol, item)

        if market is not None:
            parsed[symbol] = market
            prices[symbol] = market["price"]

    print("TOTAL MARKETS:", len(markets))
    print("TMN MARKETS READ:", len(parsed))

    if not parsed:
        raise RuntimeError("No valid TMN markets. State not saved.")

    # Fail safely if an open position has no current market price.
    missing = [
        symbol for symbol in state["positions"]
        if symbol not in prices
    ]

    if missing:
        raise RuntimeError(
            "Missing prices for open positions: "
            + ", ".join(missing)
            + ". No trades made; state not saved."
        )

    state["scan_number"] += 1
    print("SCAN:", state["scan_number"])

    reset_daily(state, prices)

    # Remove expired cooldowns.
    for symbol, until_scan in list(state["cooldowns"].items()):
        if state["scan_number"] > until_scan:
            del state["cooldowns"][symbol]

    # Check stop loss and take profit.
    for symbol in list(state["positions"]):
        position = state["positions"][symbol]
        price = prices[symbol]

        estimated_value = liquidation_value(position, price)
        net_return = (
            estimated_value / position["cost_tmn"]
        ) - 1

        if net_return <= -STOP_LOSS:
            close_position(state, symbol, price, "STOP_LOSS")

        elif net_return >= TAKE_PROFIT:
            close_position(state, symbol, price, "TAKE_PROFIT")

    equity = equity_tmn(state, prices)
    daily_loss = max(
        0,
        state["daily_start_tmn"] - equity
    )
    total_drawdown = max(0, state["initial_tmn"] - equity)

    if total_drawdown >= ENTRY_PAUSE_DRAWDOWN_TMN:
        state["risk_lock"] = True

    print("CASH:", round(state["cash_tmn"], 2))
    print("OPEN POSITIONS:", len(state["positions"]))
    print("EQUITY:", round(equity, 2))
    print("DAILY LOSS:", round(daily_loss, 2))
    print("TOTAL DRAWDOWN:", round(total_drawdown, 2))

    # Daily loss emergency: close remaining paper positions.
    if daily_loss >= MAX_DAILY_LOSS_TMN:
        print("DAILY LOSS LIMIT REACHED - CLOSING OPEN PAPER POSITIONS")

        for symbol in list(state["positions"]):
            close_position(
                state,
                symbol,
                prices[symbol],
                "DAILY_LOSS_LIMIT"
            )

        equity = equity_tmn(state, prices)
        daily_loss = max(
            0,
            state["daily_start_tmn"] - equity
        )

        print("BUYING DISABLED FOR TODAY")

    elif state.get("risk_lock"):
        print(
            "RISK LOCK ACTIVE - NEW PAPER ENTRIES DISABLED; "
            "MANUAL RESET REQUIRED AFTER REVIEW"
        )

    elif total_drawdown >= MAX_TOTAL_DRAWDOWN_TMN:
        print(
            "TOTAL DRAWDOWN LIMIT REACHED - NEW PAPER ENTRIES PAUSED; "
            "OPEN POSITIONS LEFT UNCHANGED"
        )

    else:
        candidates = []

        for symbol, market in parsed.items():
            if market["volume"] < MIN_VOLUME_TMN:
                continue

            if not (
                MIN_24H_CHANGE
                <= market["change"]
                <= MAX_24H_CHANGE
            ):
                continue

            previous = state["previous_prices"].get(symbol)

            if previous is None or previous <= 0:
                continue

            scan_rise = market["price"] / previous - 1

            if not (MIN_SCAN_RISE <= scan_rise <= MAX_SCAN_RISE):
                continue

            market["scan_rise"] = scan_rise
            candidates.append(market)

        # Prefer liquid markets with moderate 24h momentum; do not rank
        # candidates simply by the largest short-term price spike.
        candidates.sort(
            key=lambda x: (
                x["volume"],
                -abs(x["change"] - 2.5),
                -x["scan_rise"]
            ),
            reverse=True
        )

        print("ENTRY CANDIDATES:", len(candidates))

        buys = 0

        for market in candidates:
            if len(state["positions"]) >= MAX_POSITIONS:
                break

            if buys >= MAX_NEW_BUYS_PER_SCAN:
                break

            symbol = market["symbol"]

            if symbol in state["positions"]:
                continue

            until_scan = state["cooldowns"].get(symbol)

            if (
                until_scan is not None
                and state["scan_number"] <= until_scan
            ):
                continue

            current_equity = equity_tmn(state, prices)
            current_loss = max(
                0,
                state["daily_start_tmn"] - current_equity
            )
            current_total_drawdown = max(
                0,
                state["initial_tmn"] - current_equity
            )

            if current_loss >= MAX_DAILY_LOSS_TMN:
                print("DAILY LOSS LIMIT - BUYING STOPPED")
                break

            if current_total_drawdown >= MAX_TOTAL_DRAWDOWN_TMN:
                print("TOTAL DRAWDOWN LIMIT - BUYING STOPPED")
                break

            amount = min(MAX_ORDER_TMN, state["cash_tmn"])

            if amount < MIN_ORDER_TMN:
                break

            market_price = market["price"]
            fill_price = entry_fill_price(market_price)

            entry_fee = amount * PAPER_FEE
            notional = amount - entry_fee
            quantity = notional / fill_price

            state["cash_tmn"] -= amount

            state["positions"][symbol] = {
                "buy_price": fill_price,
                "market_price_at_entry": market_price,
                "quantity": quantity,
                "cost_tmn": amount,
                "entry_fee_tmn": round(entry_fee, 2),
                "entry_slippage_rate": PAPER_SLIPPAGE,
                "quote": "TMN",
                "time": now().isoformat()
            }

            state["trade_history"].append({
                "symbol": symbol,
                "action": "PAPER_BUY",
                "market_price": market_price,
                "simulated_fill_price": fill_price,
                "quantity": quantity,
                "cost_tmn": amount,
                "entry_fee_tmn": round(entry_fee, 2),
                "entry_slippage_rate": PAPER_SLIPPAGE,
                "time": now().isoformat()
            })

            buys += 1

            print(
                f"PAPER BUY: {symbol} | "
                f"MARKET: {market_price} | "
                f"SIMULATED FILL: {fill_price} | "
                f"COST: {amount:.2f} | "
                f"FEE: {entry_fee:.2f}"
            )

    # Save latest prices only after successful processing.
    state["previous_prices"] = prices

    equity = equity_tmn(state, prices)
    daily_loss = max(
        0,
        state["daily_start_tmn"] - equity
    )
    total_drawdown = max(0, state["initial_tmn"] - equity)

    print("--------------------------------")
    print("FINAL CASH:", round(state["cash_tmn"], 2))
    print("FINAL POSITIONS:", len(state["positions"]))
    print("FINAL EQUITY:", round(equity, 2))
    print("FINAL DAILY LOSS:", round(daily_loss, 2))
    print("FINAL TOTAL DRAWDOWN:", round(total_drawdown, 2))
    print("ENTRY PAUSE DRAWDOWN:", ENTRY_PAUSE_DRAWDOWN_TMN)
    print("MAX TOTAL DRAWDOWN:", MAX_TOTAL_DRAWDOWN_TMN)
    print("RISK LOCK:", state.get("risk_lock", False))
    print("MAX ORDER:", MAX_ORDER_TMN)
    print("MAX DAILY LOSS:", MAX_DAILY_LOSS_TMN)
    print("FEE PER SIDE:", PAPER_FEE)
    print("SIMULATED SLIPPAGE PER SIDE:", PAPER_SLIPPAGE)
    print("REAL TRADING: DISABLED")
    print("WITHDRAWALS: NOT USED")
    print("TIME:", now().isoformat())

    save_state(state)
    print("V6 STATE SAVED")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("ERROR:", str(error))
        raise
