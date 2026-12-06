
import json
import os
import urllib.request
from datetime import datetime, timezone

STATE_FILE = "paper_test_state.json"
INITIAL_USDT = 17.0
COINS = ["BTC", "ETH", "XRP"]
BUY_DROP = 0.01
SELL_RISE = 0.015
FEE_RATE = 0.001

def get_prices():
    url = "https://api.wallex.ir/hector/web/v1/markets"
    request = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0"}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))

    markets = data.get("result", {}).get("symbols", [])
    prices = {}

    for market in markets:
        symbol = str(market.get("symbol", "")).upper()
        if symbol in COINS:
            price = market.get("stats", {}).get("lastPrice")
            if price is None:
                price = market.get("lastPrice")
            if price is not None:
                prices[symbol] = float(price)

    if len(prices) != len(COINS):
        raise ValueError("Could not read all coin prices from Wallex.")

    return prices

def load_state():
    if not os.path.exists(STATE_FILE):
        return {
            "initial_usdt": INITIAL_USDT,
            "cash": INITIAL_USDT,
            "positions": {},
            "trade_history": []
        }

    with open(STATE_FILE, "r", encoding="utf-8") as file:
        return json.load(file)

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)

def run():
    state = load_state()
    prices = get_prices()

    print("PAPER TEST BOT - NO REAL ORDERS")
    print("--------------------------------")

    for coin in COINS:
        price = prices[coin]
        position = state["positions"].get(coin)

        print(f"{coin} PRICE: {price}")

        if position is None:
            print(f"{coin}: WAITING FOR BUY SIGNAL")
            continue

        buy_price = position["buy_price"]
        quantity = position["quantity"]
        change = (price - buy_price) / buy_price

        if change >= SELL_RISE:
            proceeds = quantity * price * (1 - FEE_RATE)
            state["cash"] += proceeds
            profit = proceeds - position["cost"]
            state["trade_history"].append({
                "coin": coin,
                "action": "PAPER_SELL",
                "price": price,
                "profit": profit,
                "time": datetime.now(timezone.utc).isoformat()
            })
            del state["positions"][coin]
            print(f"{coin}: PAPER SELL | P/L: {profit:.4f} TMN")
        else:
            print(f"{coin}: HOLD | CHANGE: {change * 100:.2f}%")

    # Divide available cash equally among coins without positions.
    available = [
        coin for coin in COINS
        if coin not in state["positions"]
    ]

    if available and state["cash"] > 0:
        allocation = state["cash"] / len(available)

        for coin in available:
            price = prices[coin]
            cost = allocation
            quantity = (cost * (1 - FEE_RATE)) / price

            state["cash"] -= cost
            state["positions"][coin] = {
                "buy_price": price,
                "quantity": quantity,
                "cost": cost
            }
            state["trade_history"].append({
                "coin": coin,
                "action": "PAPER_BUY",
                "price": price,
                "cost": cost,
                "time": datetime.now(timezone.utc).isoformat()
            })
            print(f"{coin}: PAPER BUY | COST: {cost:.4f} USDT")

    total = state["cash"]
    for coin, position in state["positions"].items():
        total += position["quantity"] * prices[coin]

    state["last_run"] = datetime.now(timezone.utc).isoformat()
    save_state(state)

    print("--------------------------------")
    print(f"CASH: {state['cash']:.4f} USDT")
    print(f"TOTAL VALUE: {total:.4f} USDT")
    print(f"INITIAL: {state['initial_usdt']:.4f} USDT")
    print(f"PAPER P/L: {total - state['initial_usdt']:.4f} USDT")
    print("PAPER TRADING ONLY - NO REAL ORDERS")

if __name__ == "__main__":
    run()
