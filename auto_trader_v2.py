
import json
import urllib.request
from pathlib import Path
from datetime import datetime, timezone

# ==========================================
# WALLEX AUTO TRADER V2
# PAPER ONLY - NO REAL ORDERS
# ==========================================

API_URL = "https://api.wallex.ir/v1/markets"
STATE_FILE = Path("auto_trader_v2_state.json")

INITIAL_TMN = 1_500_000.0
INITIAL_USDT = 0.00425  # موجودی قبلی خوانده‌شده؛ بودجه معاملاتی نیست

MAX_ORDER_TMN = 250_000.0
MAX_POSITIONS = 2
MAX_DAILY_LOSS_TMN = 50_000.0

STOP_LOSS = 0.015
TAKE_PROFIT = 0.015
PAPER_FEE = 0.001

# فیلتر اولیه حجم بازار؛ قابل تنظیم پس از بررسی داده‌های والکس
MIN_VOLUME_TMN = 500_000_000
MIN_VOLUME_USDT = 10_000

# فقط بازارهای دارای مظنه تومان اجازه خرید آزمایشی دارند.
# بازارهای USDT اسکن می‌شوند، اما تا تعیین بودجه مستقل فقط رصد می‌شوند.


def now():
    return datetime.now(timezone.utc)


def today():
    return now().date().isoformat()


def load_state():
    if not STATE_FILE.exists():
        return {
            "version": 2,
            "initial_tmn": INITIAL_TMN,
            "cash_tmn": INITIAL_TMN,
            "cash_usdt": INITIAL_USDT,
            "positions": {},
            "trade_history": [],
            "daily_date": today(),
            "daily_start_tmn": INITIAL_TMN
        }

    with STATE_FILE.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state):
    temp = STATE_FILE.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    temp.replace(STATE_FILE)


def get_markets():
    request = urllib.request.Request(
        API_URL,
        headers={"User-Agent": "Wallex-Paper-Scanner"},
        method="GET"
    )

    with urllib.request.urlopen(request, timeout=25) as response:
        data = json.loads(response.read().decode("utf-8"))

    if not data.get("success"):
        raise RuntimeError("Wallex market request was not successful")

    result = data.get("result", {})
    symbols = result.get("symbols", {})

    if not isinstance(symbols, dict) or not symbols:
        raise RuntimeError("Market data is empty or has an unknown format")

    return symbols


def read_market(symbol, item):
    if not (symbol.endswith("TMN") or symbol.endswith("USDT")):
        return None

    stats = item.get("stats") or {}

    try:
        price = float(stats.get("lastPrice") or 0)
        change = float(stats.get("24h_ch") or 0)
        volume = float(stats.get("24h_quoteVolume") or 0)
    except (TypeError, ValueError):
        return None

    if price <= 0 or volume <= 0:
        return None

    quote = "TMN" if symbol.endswith("TMN") else "USDT"

    minimum_volume = (
        MIN_VOLUME_TMN if quote == "TMN"
        else MIN_VOLUME_USDT
    )

    if volume < minimum_volume:
        return None

    return {
        "symbol": symbol,
        "price": price,
        "change": change,
        "volume": volume,
        "quote": quote
    }


def current_equity_tmn(state, prices):
    equity = state["cash_tmn"]

    for symbol, position in state["positions"].items():
        if position["quote"] != "TMN":
            continue

        price = prices.get(symbol, position["buy_price"])
        equity += position["quantity"] * price

    return equity


def reset_daily_limit_if_needed(state):
    if state.get("daily_date") != today():
        state["daily_date"] = today()
        state["daily_start_tmn"] = current_equity_tmn(
            state, {}
        )


def close_position(state, symbol, price, reason):
    position = state["positions"][symbol]

    quantity = position["quantity"]
    proceeds = quantity * price * (1 - PAPER_FEE)
    cost = position["cost_tmn"]

    profit = proceeds - cost

    state["cash_tmn"] += proceeds
    state["trade_history"].append({
        "symbol": symbol,
        "action": "PAPER_SELL",
        "price": price,
        "profit_tmn": round(profit, 2),
        "reason": reason,
        "time": now().isoformat()
    })

    del state["positions"][symbol]

    print(
        f"PAPER SELL: {symbol} | "
        f"Profit: {profit:.2f} TMN | {reason}"
    )


def main():
    print("=" * 45)
    print("WALLEX AUTO TRADER V2")
    print("PAPER ONLY - NO REAL ORDERS")
    print("=" * 45)

    state = load_state()
    reset_daily_limit_if_needed(state)

    markets = get_markets()
    candidates = []
    prices = {}

    for symbol, item in markets.items():
        market = read_market(symbol, item)

        if not market:
            continue

        prices[symbol] = market["price"]

        if market["change"] > 0:
            candidates.append(market)

    print("TOTAL MARKETS:", len(markets))
    print("QUALIFIED MARKETS:", len(candidates))

    # بررسی حد ضرر و حد سود موقعیت‌های باز
    for symbol in list(state["positions"].keys()):
        position = state["positions"][symbol]
        price = prices.get(symbol)

        if price is None:
            continue

        change = price / position["buy_price"] - 1

        if change <= -STOP_LOSS:
            close_position(state, symbol, price, "STOP_LOSS")

        elif change >= TAKE_PROFIT:
            close_position(state, symbol, price, "TAKE_PROFIT")

    equity = current_equity_tmn(state, prices)
    daily_loss = state["daily_start_tmn"] - equity

    print("TMN CASH:", round(state["cash_tmn"], 2))
    print("OPEN POSITIONS:", len(state["positions"]))
    print("DAILY LOSS:", round(max(0, daily_loss), 2))

    if daily_loss >= MAX_DAILY_LOSS_TMN:
        print("DAILY LOSS LIMIT REACHED - BUYING STOPPED")
        save_state(state)
        return

    # اولویت با بازارهای تومانی است.
    candidates.sort(
        key=lambda x: (x["quote"] == "TMN", x["change"], x["volume"]),
        reverse=True
    )

    print("-" * 45)
    print("TOP MARKET CANDIDATES")

    for market in candidates[:10]:
        print(
            market["symbol"],
            "| Price:", market["price"],
            "| 24h:", market["change"],
            "| Quote:", market["quote"]
        )

    # فقط موقعیت‌های تومانی خرید آزمایشی می‌شوند.
    for market in candidates:
        if len(state["positions"]) >= MAX_POSITIONS:
            break

        symbol = market["symbol"]
        price = market["price"]

        if market["quote"] != "TMN":
            continue

        if symbol in state["positions"]:
            continue

        order_amount = min(MAX_ORDER_TMN, state["cash_tmn"])

        if order_amount < 10_000:
            continue

        cost = order_amount
        quantity = (cost * (1 - PAPER_FEE)) / price

        state["cash_tmn"] -= cost

        state["positions"][symbol] = {
            "buy_price": price,
            "quantity": quantity,
            "cost_tmn": cost,
            "quote": "TMN",
            "time": now().isoformat()
        }

        state["trade_history"].append({
            "symbol": symbol,
            "action": "PAPER_BUY",
            "price": price,
            "cost_tmn": cost,
            "time": now().isoformat()
        })

        print(
            f"PAPER BUY: {symbol} | "
            f"Price: {price} | Cost: {cost:.2f} TMN"
        )

    print("-" * 45)
    print("USDT MARKETS: SCANNED - WATCH ONLY")
    print("REAL TRADING: DISABLED")
    print("WITHDRAWALS: NOT USED")
    print("TIME:", now().isoformat())

    save_state(state)
    print("STATE SAVED SUCCESSFULLY")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("ERROR:", str(error))
        raise
