
import json
import os
import math
import time
import urllib.request
from datetime import datetime, timezone

STATE_FILE = "paper_test_v3_state.json"

INITIAL_USDT = 17.0
COINS = ["BTC", "ETH", "XRP"]

FEE_RATE = 0.001

BUY_DROP = 0.008
SELL_RISE = 0.012
STOP_LOSS = 0.015

ALLOCATION = INITIAL_USDT / 3


def get_prices():
    url = "https://api.wallex.ir/v1/markets"
    last_error = None

    for attempt in range(2):
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0"}
            )

            with urllib.request.urlopen(req, timeout=30) as response:
                data = json.loads(
                    response.read().decode("utf-8")
                )

            symbols = data.get("result", {}).get("symbols", {})
            prices = {}

            for coin in COINS:
                market = symbols.get(coin + "USDT")

                if market:
                    value = market.get("stats", {}).get("lastPrice")

                    if value is not None:
                        price = float(value)

                        if math.isfinite(price) and price > 0:
                            prices[coin] = price

            missing = [
                coin for coin in COINS
                if coin not in prices
            ]

            if missing:
                raise RuntimeError(
                    "Missing prices: " + ", ".join(missing)
                )

            return prices

        except Exception as error:
            last_error = error
            if attempt == 0:
                time.sleep(3)

    raise RuntimeError("Price request failed: " + str(last_error))


def load_state():
    if not os.path.exists(STATE_FILE):
        return {
            "version": 3,
            "initial_usdt": INITIAL_USDT,
            "cash": INITIAL_USDT,
            "positions": {},
            "peaks": {},
            "trade_history": []
        }

    with open(STATE_FILE, "r", encoding="utf-8") as file:
        state = json.load(file)

    if state.get("version") != 3:
        raise RuntimeError("Invalid V3 state file")

    for key in ["cash", "positions", "peaks", "trade_history"]:
        if key not in state:
            raise RuntimeError("Missing state field: " + key)

    return state


def save_state(state):
    temp_file = STATE_FILE + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)

    os.replace(temp_file, STATE_FILE)


def run():
    prices = get_prices()
    state = load_state()

    print("PAPER TEST BOT - VERSION 3")
    print("NO REAL ORDERS")
    print("--------------------------------")

    for coin in COINS:
        price = prices[coin]
        peak = state["peaks"].get(coin, price)

        if price > peak:
            peak = price

        state["peaks"][coin] = peak

        print(f"{coin} PRICE: {price}")

        if coin in state["positions"]:
            position = state["positions"][coin]
            change = price / position["buy_price"] - 1

            if change >= SELL_RISE or change <= -STOP_LOSS:
                proceeds = (
                    position["quantity"]
                    * price
                    * (1 - FEE_RATE)
                )

                profit = proceeds - position["cost"]
                state["cash"] += proceeds

                action = (
                    "PAPER SELL PROFIT"
                    if change >= SELL_RISE
                    else "PAPER SELL STOP LOSS"
                )

                state["trade_history"].append({
                    "coin": coin,
                    "action": action,
                    "price": price,
                    "profit": profit,
                    "time": datetime.now(timezone.utc).isoformat()
                })

                del state["positions"][coin]
                state["peaks"][coin] = price

                print(
                    f"{coin}: {action} | "
                    f"P/L {profit:.4f} USDT"
                )

            else:
                print(
                    f"{coin}: HOLD | "
                    f"CHANGE {change * 100:.2f}%"
                )

        else:
            drop = price / peak - 1

            if drop <= -BUY_DROP:
                allocation = min(ALLOCATION, state["cash"])

                if allocation > 0:
                    quantity = (
                        allocation * (1 - FEE_RATE) / price
                    )

                    state["cash"] -= allocation

                    state["positions"][coin] = {
                        "buy_price": price,
                        "quantity": quantity,
                        "cost": allocation
                    }

                    state["trade_history"].append({
                        "coin": coin,
                        "action": "PAPER BUY",
                        "price": price,
                        "cost": allocation,
                        "time": datetime.now(timezone.utc).isoformat()
                    })

                    state["peaks"][coin] = price

                    print(
                        f"{coin}: PAPER BUY | "
                        f"COST {allocation:.4f} USDT"
                    )
                else:
                    print(f"{coin}: WAITING - NO CASH")

            else:
                print(
                    f"{coin}: WAITING | "
                    f"DROP {drop * 100:.2f}%"
                )

    total = state["cash"]

    for coin, position in state["positions"].items():
        total += position["quantity"] * prices[coin]

    save_state(state)

    print("--------------------------------")
    print(f"CASH: {state['cash']:.4f} USDT")
    print(f"TOTAL VALUE: {total:.4f} USDT")
    print(
        f"PAPER P/L: "
        f"{total - state['initial_usdt']:.4f} USDT"
    )
    print(f"OPEN POSITIONS: {len(state['positions'])}")
    print("VERSION 3 - PAPER TRADING ONLY")


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        print("BOT ERROR:", str(error))
        raise
