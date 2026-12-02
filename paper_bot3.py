
import json
import os
import urllib.request
from datetime import datetime, timezone

URL = "https://api.wallex.ir/hector/web/v1/markets"
STATE_FILE = "paper_state.json"

INITIAL_USDT = 17
COINS = ["BTC", "ETH", "XRP"]

BUY_DROP = 0.005
SELL_RISE = 0.015
PAPER_FEE_RATE = 0.001

with urllib.request.urlopen(URL, timeout=20) as response:
    data = json.loads(response.read())

markets = data["result"]["markets"]

def get_price(symbol):
    market = next(m for m in markets if m["symbol"] == symbol)
    return float(market["price"])

def now():
    return datetime.now(timezone.utc).isoformat()

usdt_price = get_price("USDTTMN")
prices = {
    coin: get_price(coin + "TMN")
    for coin in COINS
}

if os.path.exists(STATE_FILE):
    with open(STATE_FILE, "r") as f:
        state = json.load(f)
else:
    total_tmn = INITIAL_USDT * usdt_price
    allocation = total_tmn / len(COINS)

    state = {
        "initial_usdt": INITIAL_USDT,
        "coins": {
            coin: {
                "cash": allocation,
                "quantity": 0.0,
                "buy_price": None,
                "reference": prices[coin],
                "invested_cash": 0.0,
                "buy_time": None
            }
            for coin in COINS
        },
        "trade_history": []
    }

state.setdefault("trade_history", [])

for coin in COINS:
    item = state["coins"][coin]
    item.setdefault("invested_cash", 0.0)
    item.setdefault("buy_time", None)

    if item["quantity"] > 0 and item["invested_cash"] == 0:
        item["invested_cash"] = (
            item["quantity"] * item["buy_price"]
            / (1 - PAPER_FEE_RATE)
        )

for coin in COINS:
    item = state["coins"][coin]
    price = prices[coin]

    if item["quantity"] == 0:
        if price > item["reference"]:
            item["reference"] = price

        if price <= item["reference"] * (1 - BUY_DROP):
            if item["cash"] > 0:
                invested = item["cash"]
                quantity = invested * (1 - PAPER_FEE_RATE) / price

                item["quantity"] = quantity
                item["cash"] = 0.0
                item["buy_price"] = price
                item["invested_cash"] = invested
                item["buy_time"] = now()

                state["trade_history"].append({
                    "time": item["buy_time"],
                    "coin": coin,
                    "type": "BUY",
                    "price": price,
                    "quantity": quantity,
                    "invested": invested
                })

                print(coin, "PAPER BUY", price)
            else:
                print(coin, "NO CASH")
        else:
            print(coin, "WAITING", price)

    elif price >= item["buy_price"] * (1 + SELL_RISE):
        proceeds = (
            item["quantity"] * price * (1 - PAPER_FEE_RATE)
        )
        profit = proceeds - item["invested_cash"]

        state["trade_history"].append({
            "time": now(),
            "coin": coin,
            "type": "SELL",
            "buy_time": item["buy_time"],
            "buy_price": item["buy_price"],
            "sell_price": price,
            "quantity": item["quantity"],
            "invested": item["invested_cash"],
            "proceeds": proceeds,
            "profit": profit
        })

        item["cash"] = proceeds
        item["quantity"] = 0.0
        item["buy_price"] = None
        item["invested_cash"] = 0.0
        item["buy_time"] = None
        item["reference"] = price

        print(coin, "PAPER SELL", price)
        print(coin, "TRADE PROFIT TMN", round(profit, 2))

    else:
        print(coin, "HOLD", price)

realized_profit = sum(
    trade["profit"]
    for trade in state["trade_history"]
    if trade["type"] == "SELL"
)

unrealized_profit = 0.0
total_value = 0.0

for coin in COINS:
    item = state["coins"][coin]
    total_value += item["cash"]

    if item["quantity"] > 0:
        position_value = (
            item["quantity"] * prices[coin] * (1 - PAPER_FEE_RATE)
        )
        total_value += position_value
        unrealized_profit += position_value - item["invested_cash"]

print("Realized profit TMN:", round(realized_profit, 2))
print("Unrealized profit TMN:", round(unrealized_profit, 2))
print("Total value in USDT:", round(total_value / usdt_price, 4))
print("Closed trades:", sum(
    1 for trade in state["trade_history"]
    if trade["type"] == "SELL"
))
print("Paper trading only. No real orders.")

with open(STATE_FILE, "w") as f:
    json.dump(state, f, indent=2)

