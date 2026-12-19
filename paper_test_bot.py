
import json
import os
import urllib.request
from datetime import datetime, timezone

STATE_FILE = "paper_test_state.json"
INITIAL_USDT = 17.0
COINS = ["BTC", "ETH", "XRP"]

FEE_RATE = 0.001

BUY_DROP = 0.008
SELL_RISE = 0.012
STOP_LOSS = 0.015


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
            "trade_history": [],
            "references": {},
            "peak_prices": {}
        }

    with open(STATE_FILE, "r", encoding="utf-8") as f:
        state = json.load(f)

    state.setdefault("initial_usdt", INITIAL_USDT)
    state.setdefault("positions", {})
    state.setdefault("trade_history", [])
    state.setdefault("references", {})
    state.setdefault("peak_prices", {})

    return state


def save_state(state):
    temp_file = STATE_FILE + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

    os.replace(temp_file, STATE_FILE)


def run():
    prices = get_prices()
    state = load_state()

    print("PAPER TEST BOT - VERSION 4")
    print("TRAILING BUY - PAPER ONLY")
    print("NO REAL ORDERS")
    print("--------------------------------")

    for coin in COINS:
        price = prices[coin]

        if coin not in state["peak_prices"]:
            state["peak_prices"][coin] = price

        peak = state["peak_prices"][coin]

        print(f"\n{coin} PRICE: {price}")

        if coin in state["positions"]:
            position = state["positions"][coin]
            change = price / position["buy_price"] - 1

            if change >= SELL_RISE or change <= -STOP_LOSS:
                proceeds = (
                    position["quantity"] * price * (1 - FEE_RATE)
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
                state["peak_prices"][coin] = price

                print(
                    f"{coin}: {action} | "
                    f"P/L {profit:.4f} USDT"
                )

            else:
                print(
                    f"{coin}: HOLD | "
                    f"CHANGE {change * 100:.2f}%"
                )
                print(
                    f"SELL TARGET: "
                    f"{position['buy_price'] * (1 + SELL_RISE):.8f}"
                )
                print(
                    f"STOP LOSS: "
                    f"{position['buy_price'] * (1 - STOP_LOSS):.8f}"
                )

        else:
            if price > peak:
                peak = price
                state["peak_prices"][coin] = peak

            buy_price = peak * (1 - BUY_DROP)
            drop = (price / peak - 1) * 100

            print(f"RECENT PEAK: {peak}")
            print(f"BUY TARGET: {buy_price}")
            print(f"DROP FROM PEAK: {drop:.2f}%")

            if price <= buy_price:
                allocation = min(
                    state["initial_usdt"] / 3,
                    state["cash"]
                )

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

                    state["peak_prices"][coin] = price

                    print(
                        f"{coin}: PAPER BUY | "
                        f"COST {allocation:.4f} USDT"
                    )
                else:
                    print(f"{coin}: WAITING - NO CASH")

            else:
                remaining = (price / buy_price - 1) * 100

                print(
                    f"{coin}: WAITING | "
                    f"NEED DROP: {remaining:.2f}% "
                    f"TO BUY"
                )

    total = state["cash"]

    for coin, position in state["positions"].items():
        total += position["quantity"] * prices[coin]

    save_state(state)

    print("\n--------------------------------")
    print(f"CASH: {state['cash']:.4f} USDT")
    print(f"TOTAL VALUE: {total:.4f} USDT")
    print(
        f"PAPER P/L: "
        f"{total - state['initial_usdt']:.4f} USDT"
    )
    print(f"OPEN POSITIONS: {len(state['positions'])}")
    print("PAPER ONLY - NO REAL ORDERS")


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        print("BOT ERROR:", str(error))
        raise
