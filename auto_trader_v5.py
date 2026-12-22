
import json
import urllib.request
from pathlib import Path
from datetime import datetime, timezone

# ==========================================
# WALLEX AUTO TRADER V5
# PAPER ONLY - NO REAL ORDERS
# ALL TMN MARKETS
# ==========================================

API_URL = "https://api.wallex.ir/v1/markets"
STATE_FILE = Path("auto_trader_v5_state.json")

INITIAL_TMN = 1_500_000.0

MAX_ORDER_TMN = 250_000.0
MAX_POSITIONS = 2
MAX_DAILY_LOSS_TMN = 50_000.0

# Conservative TMN taker fee from the fee test
PAPER_FEE = 0.003

STOP_LOSS = 0.015
TAKE_PROFIT = 0.02

MIN_ORDER_TMN = 50_000.0
MIN_VOLUME_TMN = 500_000_000.0

MIN_24H_CHANGE = 0.5
MAX_24H_CHANGE = 8.0
MIN_SCAN_RISE = 0.0015

COOLDOWN_SCANS = 4

EXCLUDED = {
    "USDT", "USDC", "DAI", "EUR", "TRY"
}


def now():
    return datetime.now(timezone.utc)


def today():
    return now().date().isoformat()


def new_state():
    return {
        "version": 5,
        "initial_tmn": INITIAL_TMN,
        "cash_tmn": INITIAL_TMN,
        "positions": {},
        "trade_history": [],
        "cooldowns": {},
        "previous_prices": {},
        "scan_number": 0,
        "daily_date": today(),
        "daily_start_tmn": INITIAL_TMN
    }


def load_state():
    if not STATE_FILE.exists():
        return new_state()

    with STATE_FILE.open("r", encoding="utf-8") as f:
        state = json.load(f)

    if state.get("version") != 5:
        raise RuntimeError(
            "Invalid V5 state. Do not reuse V4 or V3 state."
        )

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
            "User-Agent": "Wallex-Paper-Trader-V5",
            "Accept": "application/json"
        },
        method="GET"
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.loads(
            response.read().decode("utf-8")
        )

    if not data.get("success"):
        raise RuntimeError("Wallex market request failed")

    symbols = data.get("result", {}).get("symbols", {})

    if not isinstance(symbols, dict) or not symbols:
        raise RuntimeError("Market data unavailable")

    return symbols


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
        volume = float(
            stats.get("24h_quoteVolume") or 0
        )
    except (TypeError, ValueError):
        return None

    if price <= 0:
        return None

    return {
        "symbol": symbol,
        "price": price,
        "change": change,
        "volume": volume
    }


def equity_tmn(state, prices):
    # Net liquidation value:
    # Open positions are valued after estimated exit fee.
    total = state["cash_tmn"]

    for symbol, position in state["positions"].items():
        price = prices.get(
            symbol,
            position["buy_price"]
        )

        proceeds = (
            position["quantity"]
            * price
            * (1 - PAPER_FEE)
        )

        total += proceeds

    return total


def reset_daily(state, prices):
    if state.get("daily_date") != today():
        state["daily_date"] = today()
        state["daily_start_tmn"] = equity_tmn(
            state, prices
        )


def close_position(state, symbol, price, reason):
    position = state["positions"][symbol]

    gross_value = position["quantity"] * price
    exit_fee = gross_value * PAPER_FEE
    proceeds = gross_value - exit_fee

    profit = proceeds - position["cost_tmn"]

    net_percent = (
        profit / position["cost_tmn"] * 100
    )

    state["cash_tmn"] += proceeds

    state["trade_history"].append({
        "symbol": symbol,
        "action": "PAPER_SELL",
        "price": price,
        "proceeds_tmn": round(proceeds, 2),
        "profit_tmn": round(profit, 2),
        "net_percent": round(net_percent, 3),
        "entry_fee_tmn": position["entry_fee_tmn"],
        "exit_fee_tmn": round(exit_fee, 2),
        "reason": reason,
        "time": now().isoformat()
    })

    del state["positions"][symbol]

    state["cooldowns"][symbol] = (
        state["scan_number"] + COOLDOWN_SCANS
    )

    print(
        f"PAPER SELL: {symbol} | "
        f"NET PROFIT: {profit:.2f} TMN | "
        f"RETURN: {net_percent:.2f}% | "
        f"REASON: {reason}"
    )


def main():
    print("=" * 48)
    print("WALLEX AUTO TRADER V5")
    print("PAPER ONLY - NO REAL ORDERS")
    print("ALL TMN MARKETS")
    print("=" * 48)

    state = load_state()
    state["scan_number"] += 1

    markets = get_markets()

    parsed = {}
    prices = {}

    # Read all TMN markets
    for symbol, item in markets.items():
        market = parse_market(symbol, item)

        if market is not None:
            parsed[symbol] = market
            prices[symbol] = market["price"]

    print("SCAN:", state["scan_number"])
    print("TOTAL MARKETS:", len(markets))
    print("TMN MARKETS READ:", len(parsed))

    reset_daily(state, prices)

    # Remove expired cooldowns
    for symbol, until_scan in list(
        state["cooldowns"].items()
    ):
        if state["scan_number"] > until_scan:
            del state["cooldowns"][symbol]

    # Check open positions
    for symbol in list(state["positions"]):
        if symbol not in prices:
            continue

        position = state["positions"][symbol]
        price = prices[symbol]

        estimated_proceeds = (
            position["quantity"]
            * price
            * (1 - PAPER_FEE)
        )

        net_return = (
            estimated_proceeds
            / position["cost_tmn"]
        ) - 1

        if net_return <= -STOP_LOSS:
            close_position(
                state, symbol, price, "STOP_LOSS"
            )

        elif net_return >= TAKE_PROFIT:
            close_position(
                state, symbol, price, "TAKE_PROFIT"
            )

    equity = equity_tmn(state, prices)

    daily_loss = max(
        0,
        state["daily_start_tmn"] - equity
    )

    print("CASH:", round(state["cash_tmn"], 2))
    print("POSITIONS:", len(state["positions"]))
    print("EQUITY:", round(equity, 2))
    print("DAILY LOSS:", round(daily_loss, 2))
    print("COOLDOWNS:", state["cooldowns"])

    # Find entry candidates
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

        scan_rise = (
            market["price"] / previous
        ) - 1

        if scan_rise < MIN_SCAN_RISE:
            continue

        candidates.append(market)

    candidates.sort(
        key=lambda x: (
            x["change"],
            x["volume"]
        ),
        reverse=True
    )

    print("ENTRY CANDIDATES:", len(candidates))

    for market in candidates[:10]:
        print(
            market["symbol"],
            "| PRICE:", market["price"],
            "| CHANGE:", market["change"],
            "| VOLUME:", market["volume"]
        )

    # Daily loss protection
    if daily_loss >= MAX_DAILY_LOSS_TMN:
        print("DAILY LOSS LIMIT - BUYING STOPPED")

    else:
        for market in candidates:
            if len(state["positions"]) >= MAX_POSITIONS:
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

            if current_loss >= MAX_DAILY_LOSS_TMN:
                print("DAILY LOSS LIMIT - BUYING STOPPED")
                break

            amount = min(
                MAX_ORDER_TMN,
                state["cash_tmn"]
            )

            if amount < MIN_ORDER_TMN:
                break

            price = market["price"]

            # Amount includes entry fee
            entry_fee = amount * PAPER_FEE
            quantity = (amount - entry_fee) / price

            state["cash_tmn"] -= amount

            state["positions"][symbol] = {
                "buy_price": price,
                "quantity": quantity,
                "cost_tmn": amount,
                "entry_fee_tmn": round(entry_fee, 2),
                "quote": "TMN",
                "time": now().isoformat()
            }

            state["trade_history"].append({
                "symbol": symbol,
                "action": "PAPER_BUY",
                "price": price,
                "quantity": quantity,
                "cost_tmn": amount,
                "entry_fee_tmn": round(entry_fee, 2),
                "time": now().isoformat()
            })

            print(
                f"PAPER BUY: {symbol} | "
                f"PRICE: {price} | "
                f"COST: {amount:.2f} | "
                f"FEE: {entry_fee:.2f}"
            )

    state["previous_prices"] = prices

    print("--------------------------------")
    print("TMN MARKETS: SCANNED")
    print("USDT MARKETS: WATCH ONLY")
    print("REAL TRADING: DISABLED")
    print("WITHDRAWALS: NOT USED")
    print("TIME:", now().isoformat())

    save_state(state)
    print("STATE SAVED")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("ERROR:", str(error))
        raise
