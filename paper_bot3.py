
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
STOP_LOSS = 0.03
PAPER_FEE_RATE = 0.001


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


# خواندن وضعیت قبلی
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


# حفظ و تکمیل اطلاعات قبلی
for coin in COINS:
    item = state["coins"][coin]

    item.setdefault("invested_cash", 0.0)
    item.setdefault("buy_time", None)

    if item["quantity"] > 0 and item["invested_cash"] == 0:
        item["invested_cash"] = (
            item["quantity"] * item["buy_price"]
            / (1 - PAPER_FEE_RATE)
        )

    # ثبت موقعیت‌های قدیمی در تاریخچه
    if item["quantity"] > 0 and item["buy_time"] is None:
        migration_time = now()
        item["buy_time"] = migration_time

        state["trade_history"].append({
            "time": migration_time,
            "coin": coin,
            "type": "BUY",
            "price": item["buy_price"],
            "quantity": item["quantity"],
            "invested": item["invested_cash"],
            "legacy_import": True,
            "note": "Original buy time unknown; imported existing position"
        })

        print(coin, "OLD POSITION ADDED TO HISTORY")


# اجرای معاملات
for coin in COINS:
    item = state["coins"][coin]
    price = prices[coin]

    if item["quantity"] == 0:

        if price > item["reference"]:
            item["reference"] = price

        if price <= item["reference"] * (1 - BUY_DROP):

            if item["cash"] > 0:
                invested = item["cash"]

                quantity = (
                    invested * (1 - PAPER_FEE_RATE) / price
                )

                buy_time = now()

                item["quantity"] = quantity
                item["cash"] = 0.0
                item["buy_price"] = price
                item["invested_cash"] = invested
                item["buy_time"] = buy_time

                # حد ضرر فقط برای خرید جدید
                item["stop_loss_price"] = (
                    price * (1 - STOP_LOSS)
                )

                state["trade_history"].append({
                    "time": buy_time,
                    "coin": coin,
                    "type": "BUY",
                    "price": price,
                    "quantity": quantity,
                    "invested": invested,
                    "stop_loss_price": item["stop_loss_price"],
                    "stop_loss_rate": STOP_LOSS
                })

                print(coin, "PAPER BUY", price)
                print(
                    coin,
                    "STOP LOSS PRICE",
                    round(item["stop_loss_price"], 2)
                )

            else:
                print(coin, "NO CASH")

        else:
            print(coin, "WAITING", price)

    else:

        stop_loss_price = item.get("stop_loss_price")

        # بررسی حد ضرر خریدهای جدید
        if (
            stop_loss_price is not None
            and price <= stop_loss_price
        ):
            exit_type = "STOP_LOSS"
            exit_reason = "3 percent stop loss"

        # بررسی حد سود
        elif price >= item["buy_price"] * (1 + SELL_RISE):
            exit_type = "SELL"
            exit_reason = "Take profit"

        else:
            print(coin, "HOLD", price)
            continue

        proceeds = (
            item["quantity"] * price * (1 - PAPER_FEE_RATE)
        )

        profit = proceeds - item["invested_cash"]

        sell_time = now()

        state["trade_history"].append({
            "time": sell_time,
            "coin": coin,
            "type": exit_type,
            "reason": exit_reason,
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

        # پاک کردن حد ضرر بعد از بسته شدن موقعیت
        item.pop("stop_loss_price", None)

        print(coin, exit_type, price)
        print(coin, "TRADE PROFIT TMN", round(profit, 2))


# محاسبه سود و زیان
realized_profit = sum(
    trade.get("profit", 0)
    for trade in state["trade_history"]
    if trade["type"] in ("SELL", "STOP_LOSS")
)

unrealized_profit = 0.0
total_value = 0.0

for coin in COINS:
    item = state["coins"][coin]

    total_value += item["cash"]

    if item["quantity"] > 0:
        position_value = (
            item["quantity"] * prices[coin]
            * (1 - PAPER_FEE_RATE)
        )

        total_value += position_value

        unrealized_profit += (
            position_value - item["invested_cash"]
        )


closed_trades = sum(
    1 for trade in state["trade_history"]
    if trade["type"] in ("SELL", "STOP_LOSS")
)

buy_trades = sum(
    1 for trade in state["trade_history"]
    if trade["type"] == "BUY"
)


# گزارش نهایی
print("Realized profit TMN:", round(realized_profit, 2))
print("Unrealized profit TMN:", round(unrealized_profit, 2))
print("Total value in USDT:", round(total_value / usdt_price, 4))
print("Buy records:", buy_trades)
print("Closed trades:", closed_trades)
print("Paper trading only. No real orders.")


# ذخیره وضعیت
with open(STATE_FILE, "w") as f:
    json.dump(state, f, indent=2)

