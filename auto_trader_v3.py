
import json
import urllib.request
from pathlib import Path
from datetime import datetime, timezone

# ==========================================
# WALLEX AUTO TRADER V3
# PAPER ONLY - NO REAL ORDERS
# ==========================================

API_URL = "https://api.wallex.ir/v1/markets"
STATE_FILE = Path("auto_trader_v3_state.json")

INITIAL_TMN = 1_500_000.0
INITIAL_USDT = 0.00425

MAX_ORDER_TMN = 250_000.0
MAX_POSITIONS = 2
MAX_DAILY_LOSS_TMN = 50_000.0

STOP_LOSS = 0.015
TAKE_PROFIT = 0.02
PAPER_FEE = 0.001

COOLDOWN_SCANS = 4
MIN_VOLUME_TMN = 500_000_000
MIN_VOLUME_USDT = 10_000

EXCLUDED = {
    "USDT", "USDC", "DAI", "EUR", "TRY"
}


def now():
    return datetime.now(timezone.utc)


def today():
    return now().date().isoformat()


def load_state():
    if not STATE_FILE.exists():
        return {
            "version": 3,
            "initial_tmn": INITIAL_TMN,
            "cash_tmn": INITIAL_TMN,
            "cash_usdt": INITIAL_USDT,
            "positions": {},
            "trade_history": [],
            "cooldowns": {},
            "scan_number": 0,
            "daily_date": today(),
            "daily_start_tmn": INITIAL_TMN
        }

    with STATE_FILE.open("r", encoding="utf-8") as f:
        state = json.load(f)

    state.setdefault("positions", {})
    state.setdefault("trade_history", [])
    state.setdefault("cooldowns", {})
    state.setdefault("scan_number", 0)
    return state


def save_state(state):
    temp = STATE_FILE.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    temp.replace(STATE_FILE)


def get_markets():
    request = urllib.request.Request(
        API_URL,
        headers={"User-Agent": "Wallex-Paper-Trader-V3"},
        method="GET"
    )

    with urllib.request.urlopen(request, timeout=25) as response:
        data = json.loads(response.read().decode("utf-8"))

    if not data.get("success"):
        raise RuntimeError("Wallex market request failed")

    symbols = data.get("result", {}).get("symbols", {})

    if not isinstance(symbols, dict) or not symbols:
        raise RuntimeError("Market data unavailable")

    return symbols


def parse_market(symbol, item):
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

    base = symbol[:-3] if quote == "TMN" else symbol[:-4]

    if base in EXCLUDED:
        return None

    return {
        "symbol": symbol,
        "price": price,
        "change": change,
        "volume": volume,
        "quote": quote
    }


def equity_tmn(state, prices):
    total = state["cash_tmn"]

    for symbol, position in state["positions"].items():
        if position["quote"] == "TMN":
            price = prices.get(symbol, position["buy_price"])
            total += position["quantity"] * price

    return total


def reset_daily(state, prices):
    if state.get("daily_date") != today():
        state["daily_date"] = today()
        state["daily_start_tmn"] = equity_tmn(state, prices)


def close_position(state, symbol, price, reason):
    position = state["positions"][symbol]

    proceeds = (
        position["quantity"] * price * (1 - PAPER_FEE)
    )

    profit = proceeds - position["cost_tmn"]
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

    if reason == "STOP_LOSS":
        state["cooldowns"][symbol] = COOLDOWN_SCANS

    print(
        f"SELL {symbol} | "
        f"Profit: {profit:.2f} TMN | {reason}"
    )


def main():
    print("=" * 45)
    print("WALLEX AUTO TRADER V3")
    print("PAPER ONLY - NO REAL ORDERS")
    print("=" * 45)

    state = load_state()
    state["scan_number"] += 1

    # کاهش دوره انتظار در هر اجرای جدید
    for symbol in list(state["cooldowns"]):
        state["cooldowns"][symbol] -= 1

        if state["cooldowns"][symbol] <= 0:
            del state["cooldowns"][symbol]

    markets = get_markets()
    candidates = []
    prices = {}

    for symbol, item in markets.items():
        market = parse_market(symbol, item)

        if market:
            prices[symbol] = market["price"]
            if market["change"] > 0:
                candidates.append(market)

    print("SCAN:", state["scan_number"])
    print("TOTAL MARKETS:", len(markets))
    print("QUALIFIED:", len(candidates))

    # بررسی موقعیت‌های باز
    for symbol in list(state["positions"]):
        price = prices.get(symbol)

        if price is None:
            continue

        position = state["positions"][symbol]
        change = price / position["buy_price"] - 1

        if change <= -STOP_LOSS:
            close_position(state, symbol, price, "STOP_LOSS")

        elif change >= TAKE_PROFIT:
            close_position(state, symbol, price, "TAKE_PROFIT")

    reset_daily(state, prices)

    equity = equity_tmn(state, prices)
    daily_loss = state["daily_start_tmn"] - equity

    print("CASH:", round(state["cash_tmn"], 2))
    print("POSITIONS:", len(state["positions"]))
    print("DAILY LOSS:", round(max(0, daily_loss), 2))
    print("COOLDOWNS:", state["cooldowns"])

    if daily_loss >= MAX_DAILY_LOSS_TMN:
        print("DAILY LOSS LIMIT - BUYING STOPPED")
        save_state(state)
        return

    # اولویت‌بندی بازارهای تومانی
    candidates.sort(
        key=lambda x: (
            x["quote"] == "TMN",
            x["change"],
            x["volume"]
        ),
        reverse=True
    )

    for market in candidates[:10]:
        print(
            market["symbol"],
            market["price"],
            market["change"]
        )

    # خرید آزمایشی
    for market in candidates:
        if len(state["positions"]) >= MAX_POSITIONS:
            break

        symbol = market["symbol"]

        if market["quote"] != "TMN":
            continue

        if symbol in state["positions"]:
            continue

        if symbol in state["cooldowns"]:
            print("COOLDOWN:", symbol)
            continue

        amount = min(MAX_ORDER_TMN, state["cash_tmn"])

        if amount < 10_000:
            break

        quantity = amount * (1 - PAPER_FEE) / market["price"]

        state["cash_tmn"] -= amount

        state["positions"][symbol] = {
            "buy_price": market["price"],
            "quantity": quantity,
            "cost_tmn": amount,
            "quote": "TMN",
            "time": now().isoformat()
        }

        state["trade_history"].append({
            "symbol": symbol,
            "action": "PAPER_BUY",
            "price": market["price"],
            "cost_tmn": amount,
            "time": now().isoformat()
        })

        print(
            f"PAPER BUY: {symbol} | "
            f"Price: {market['price']} | "
            f"Cost: {amount:.2f}"
        )

    print("--------------------------------")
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
