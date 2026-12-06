
import json
import os
import urllib.request
from datetime import datetime, timezone

STATE_FILE = "paper_test_state.json"
INITIAL_USDT = 17.0
COINS = ["BTC", "ETH", "XRP"]
FEE_RATE = 0.001
BUY_DROP = 0.01
SELL_RISE = 0.015


def get_prices():
    url = "https://api.wallex.ir/hector/web/v1/markets"
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0"}
    )
    with urllib.request.urlopen(req, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))

    result = data.get("result", {})
    markets = result.get("symbols", {})
    if isinstance(markets, list):
        items = markets
    else:
        items = markets.values()

    prices = {}
    for market in items:
        symbol = str(market.get("symbol", "")).upper()
        if symbol in COINS:
            stats = market.get("stats", {})
            price = stats.get("lastPrice") or market.get("lastPrice")
            if price:
                prices[symbol] = float(price)

    if len(prices) != len(COINS):
        raise RuntimeError(
            "Could not read all coin prices. No state was changed."
        )
    return prices


def load_state():
    if not os.path.exists(STATE_FILE):
        return {
            "initial_usdt": INITIAL_USDT,
            "cash": INITIAL_USDT,
            "positions": {},
            "trade_history": []
        }

    with open(STATE_FILE, "r", encoding="utf-8") as f:
        state = json.load(f)

    required = ["initial_usdt", "cash", "positions", "trade_history"]
    if not all(key in state for key in required):
        raise ValueError("Invalid paper test state file.")
    return state


def run():
    prices = get_prices()
    state = load_state()

    print("PAPER TEST - NO REAL ORDERS")
    print("--------------------------------")

    # Sell only when the simulated gain reaches the target.
    for coin in list(state["positions"]):
        position = state["positions"][coin]
        price = prices[coin]
        change = price / position["buy_price"] - 1

        if change >= SELL_RISE:
            proceeds = (
                position["quantity"] * price * (1 - FEE_RATE)
            )
            profit = proceeds - position["cost"]
            state["cash"] += proceeds

            state["trade_history"].append({
                "coin": coin,
                "action": "PAPER_SELL",
                "price": price,
                "profit": profit,
                "time": datetime.now(timezone.utc).isoformat()
            })
            del state["positions"][coin]
            print(f"{coin}: PAPER SELL | P/L {profit:.4f} USDT")
        else:
            print(f"{coin}: HOLD | CHANGE {change * 100:.2f}%")

    # Use one third of the original capital for each coin.
    allocation = state["initial_usdt"] / len(COINS)

    for coin in COINS:
        if coin in state["positions"]:
            continue

        # Do not buy unless cash covers the planned allocation.
        if state["cash"] < allocation:
            continue

        price = prices[coin]
        quantity = allocation * (1 - FEE_RATE) / price
        state["cash"] -= allocation

        state["positions"][coin] = {
            "buy_price": price,
            "quantity": quantity,
            "cost": allocation
        }

        state["trade_history"].append({
            "coin": coin,
            "action": "PAPER_BUY",
            "price": price,
            "cost": allocation,
            "time": datetime.now(timezone.utc).isoformat()
        })
        print(f"{coin}: PAPER BUY | COST {allocation:.4f} USDT")

    total = state["cash"]
    for coin, position in state["positions"].items():
        total += position["quantity"] * prices[coin]

    state["last_run"] = datetime.now(timezone.utc).isoformat()

    temp_file = STATE_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(temp_file, STATE_FILE)

    print("--------------------------------")
    print(f"CASH: {state['cash']:.4f} USDT")
    print(f"TOTAL VALUE: {total:.4f} USDT")
    print(f"PAPER P/L: {total - state['initial_usdt']:.4f} USDT")
    print("PAPER TRADING ONLY - NO REAL ORDERS")


if __name__ == "__main__":
    run()
