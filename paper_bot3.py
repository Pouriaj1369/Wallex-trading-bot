
import json
import os
import urllib.request
from datetime import datetime, timezone

URL = "https://api.wallex.ir/hector/web/v1/markets"
STATE_FILE = "paper_state.json"

COINS = ["BTC", "ETH", "XRP"]
PAPER_FEE_RATE = 0.001
HISTORY_LIMIT = 24
TREND_PERIOD = 12


def now():
    return datetime.now(timezone.utc).isoformat()


# دریافت قیمت بازار
with urllib.request.urlopen(URL, timeout=20) as response:
    data = json.loads(response.read())

markets = data["result"]["markets"]


def get_price(symbol):
    market = next(
        (m for m in markets if m["symbol"] == symbol),
        None
    )
    if market is None:
        raise ValueError(f"Market not found: {symbol}")
    return float(market["price"])


usdt_price = get_price("USDTTMN")
prices = {
    coin: get_price(coin + "TMN")
    for coin in COINS
}


# خواندن سوابق قبلی
if not os.path.exists(STATE_FILE):
    raise FileNotFoundError(
        "paper_state.json not found. Existing history must be preserved."
    )

with open(STATE_FILE, "r") as f:
    state = json.load(f)


# حفظ اطلاعات قبلی
state.setdefault("trade_history", [])
state.setdefault("price_history", {})

for coin in COINS:
    if coin not in state["coins"]:
        raise ValueError(f"Existing position missing: {coin}")

    state["price_history"].setdefault(coin, [])

    # ثبت قیمت جدید
    state["price_history"][coin].append({
        "time": now(),
        "price": prices[coin]
    })

    state["price_history"][coin] = (
        state["price_history"][coin][-HISTORY_LIMIT:]
    )


print("MARKET OBSERVATION")
print("------------------")

for coin in COINS:
    history = state["price_history"][coin]
    current_price = prices[coin]

    print(coin, "CURRENT PRICE:", current_price)

    if len(history) < TREND_PERIOD:
        print(
            coin,
            "TREND: COLLECTING DATA",
            len(history),
            "/",
            TREND_PERIOD
        )
    else:
        recent = [
            item["price"]
            for item in history[-TREND_PERIOD:]
        ]

        average = sum(recent) / len(recent)

        if current_price > average:
            trend = "UP"
        elif current_price < average:
            trend = "DOWN"
        else:
            trend = "SIDEWAYS"

        print(coin, "TREND:", trend)
        print(coin, "AVERAGE PRICE:", round(average, 2))


# محاسبه ارزش فعلی دارایی‌ها
total_value = 0.0
unrealized_profit = 0.0

for coin in COINS:
    item = state["coins"][coin]

    total_value += item["cash"]

    if item["quantity"] > 0:
        position_value = (
            item["quantity"]
            * prices[coin]
            * (1 - PAPER_FEE_RATE)
        )

        total_value += position_value

        invested = item.get("invested_cash", 0.0)

        unrealized_profit += position_value - invested


realized_profit = sum(
    trade.get("profit", 0)
    for trade in state["trade_history"]
    if trade.get("type") in ("SELL", "STOP_LOSS")
)

print("------------------")
print("Realized profit TMN:", round(realized_profit, 2))
print("Unrealized profit TMN:", round(unrealized_profit, 2))
print("Total value in USDT:", round(total_value / usdt_price, 4))
print("Buy records:", sum(
    1 for trade in state["trade_history"]
    if trade.get("type") == "BUY"
))
print("Closed trades:", sum(
    1 for trade in state["trade_history"]
    if trade.get("type") in ("SELL", "STOP_LOSS")
))

print("OBSERVATION ONLY - NO BUY OR SELL")
print("Paper trading only. No real orders.")


# ذخیره سوابق
with open(STATE_FILE, "w") as f:
    json.dump(state, f, indent=2)
