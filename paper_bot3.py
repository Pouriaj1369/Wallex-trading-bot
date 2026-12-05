
import json
import os
import urllib.request
from datetime import datetime, timezone

URL = "https://api.wallex.ir/hector/web/v1/markets"
STATE_FILE = "paper_state.json"

COINS = ["BTC", "ETH", "XRP"]

PAPER_FEE_RATE = 0.001
HISTORY_LIMIT = 100
TREND_PERIOD = 12
SHORT_PERIOD = 3

BUY_THRESHOLD = 0.001
SELL_THRESHOLD = 0.001


def now():
    return datetime.now(timezone.utc).isoformat()


# دریافت قیمت‌ها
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


# خواندن اطلاعات قبلی
if not os.path.exists(STATE_FILE):
    raise FileNotFoundError(
        "paper_state.json missing. Existing state must be preserved."
    )

with open(STATE_FILE, "r") as f:
    state = json.load(f)


if "coins" not in state:
    raise ValueError("Existing coin positions are missing.")

state.setdefault("trade_history", [])
state.setdefault("price_history", {})
state.setdefault("signal_history", {})
state.setdefault("last_signal", {})


# ثبت قیمت جدید
for coin in COINS:

    if coin not in state["coins"]:
        raise ValueError(f"Position missing: {coin}")

    state["price_history"].setdefault(coin, [])

    state["price_history"][coin].append({
        "time": now(),
        "price": prices[coin]
    })

    state["price_history"][coin] = (
        state["price_history"][coin][-HISTORY_LIMIT:]
    )


print("MARKET SIGNAL ANALYSIS")
print("----------------------")

signals = {}

for coin in COINS:

    history = state["price_history"][coin]
    current_price = prices[coin]

    print(coin, "PRICE:", current_price)

    if len(history) < TREND_PERIOD:

        signal = "COLLECTING DATA"

        print(
            coin,
            "DATA:",
            len(history),
            "/",
            TREND_PERIOD
        )

    else:

        recent_prices = [
            item["price"]
            for item in history[-TREND_PERIOD:]
        ]

        short_prices = recent_prices[-SHORT_PERIOD:]

        long_average = sum(recent_prices) / len(recent_prices)

        short_average = sum(short_prices) / len(short_prices)

        if (
            short_average > long_average * (1 + BUY_THRESHOLD)
            and current_price > long_average
        ):
            signal = "BUY_WATCH"

        elif (
            short_average < long_average * (1 - SELL_THRESHOLD)
            and current_price < long_average
        ):
            signal = "SELL_REVIEW"

        else:
            signal = "WAIT"

        print(coin, "SHORT AVERAGE:", round(short_average, 2))
        print(coin, "LONG AVERAGE:", round(long_average, 2))

    signals[coin] = signal

    print(coin, "SIGNAL:", signal)

    # ثبت تغییر سیگنال‌ها
    previous_signal = state["last_signal"].get(coin)

    if signal != previous_signal:

        state["signal_history"].setdefault(coin, [])

        state["signal_history"][coin].append({
            "time": now(),
            "signal": signal,
            "price": current_price
        })

        state["signal_history"][coin] = (
            state["signal_history"][coin][-100:]
        )

        state["last_signal"][coin] = signal

        print(coin, "SIGNAL CHANGED:", signal)


# محاسبه ارزش دارایی‌های قبلی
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

        unrealized_profit += (
            position_value - invested
        )


realized_profit = sum(
    trade.get("profit", 0)
    for trade in state["trade_history"]
    if trade.get("type") in ("SELL", "STOP_LOSS")
)


buy_records = sum(
    1 for trade in state["trade_history"]
    if trade.get("type") == "BUY"
)

closed_trades = sum(
    1 for trade in state["trade_history"]
    if trade.get("type") in ("SELL", "STOP_LOSS")
)


print("----------------------")
print("Realized profit TMN:", round(realized_profit, 2))
print("Unrealized profit TMN:", round(unrealized_profit, 2))
print("Total value in USDT:", round(total_value / usdt_price, 4))
print("Buy records:", buy_records)
print("Closed trades:", closed_trades)

print("----------------------")
print("SIGNALS ONLY - NO TRADES")
print("Existing positions preserved.")
print("Paper trading only. No real orders.")


# ذخیره اطلاعات جدید بدون تغییر موقعیت‌های قبلی
with open(STATE_FILE, "w") as f:
    json.dump(state, f, indent=2)

