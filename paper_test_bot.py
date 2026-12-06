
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
    url = "https://api.wallex.ir/v1/markets"
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0"}
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))

    symbols = data.get("result", {}).get("symbols", {})
    prices = {}

    for coin in COINS:
        market = symbols.get(coin + "USDT")

        if market:
            price = market.get("stats", {}).get("lastPrice")
            if price is not None:
                prices[coin] = float(price)

    missing = [coin for coin in COINS if coin not in prices]

    if missing:
        raise RuntimeError(
            "Missing prices: " + ", ".join(missing)
        )

    return prices


def load_state():
    if not os.path.exists(STATE_FILE):
        return {
            "initial_usdt": INITIAL_USDT,
            "cash": INITIAL_USDT,
            "positions": {},
            "trade_history": {},
            "references": {}
        }

    with open(STATE_FILE, "r", encoding="utf-8") as f:
        state = json.load(f)

    for key, default in {
        "initial_usdt": INITIAL_USDT,
        "cash": INITIAL_USDT,
        "positions": {},
        "trade_history": [],
        "references": {}
    }.items():
        if key not in state:
            state[key] = default

    return state


def save_state(state):
    temp_file = STATE_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(temp_file, STATE_FILE)


def run():
    print("PAPER TEST - NO REAL ORDERS")
    print("--------------------------------")

    prices = get_prices()
    state = load_state()

    for coin in COINS:
        price = prices[coin]
        reference = state["references"].get(coin, price)
        state["references"][coin] = reference

        print(f"{coin} PRICE: {price}")

        if coin in state["positions"]:
            position = state["positions"][coin]
            change = price / position["buy_price"] - 1

            if change >= SELL_RISE:
                proceeds = position["quantity"] * price * (1 - FEE_RATE)
                profit = proceeds - position["cost"]
                state["cash"] += proceeds
                del state["positions"][coin]

                state["trade_history"].append({
                    "coin": coin,
                    "action": "PAPER_SELL",
                    "price": price,
                    "profit": profit,
                    "time": datetime.now(timezone.utc).isoformat()
                })

                print(f"{coin}: PAPER SELL | P/L {profit:.4f} USDT")
            else:
                print(f"{coin}: HOLD | CHANGE {change * 100:.2f}%")

        else:
            drop = price / reference - 1

            if drop <= -BUY_DROP:
                allocation = min(state["initial_usdt"] / 3, state["cash"])

                if allocation > 0:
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

                    state["references"][coin] = price
                    print(f"{coin}: PAPER BUY | COST {allocation:.4f} USDT")
                else:
                    print(f"{coin}: WAITING - NO CASH")
            else:
                print(f"{coin}: WAITING | CHANGE {drop * 100:.2f}%")

    total = state["cash"]

    for coin, position in state["positions"].items():
        total += position["quantity"] * prices[coin]

    save_state(state)

    print("--------------------------------")
    print(f"CASH: {state['cash']:.4f} USDT")
    print(f"TOTAL VALUE: {total:.4f} USDT")
    print(f"PAPER P/L: {total - state['initial_usdt']:.4f} USDT")
    print(f"OPEN POSITIONS: {len(state['positions'])}")
    print("PAPER TRADING ONLY - NO REAL ORDERS")


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        print("BOT ERROR:", str(error))
        raise

