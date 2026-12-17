
import json
import os
import urllib.request
from datetime import datetime, timezone

# =====================================
# WALLEX AUTO SCANNER - PAPER ONLY
# NO REAL ORDERS
# =====================================

API_URL = "https://api.wallex.ir/v1/markets"
STATE_FILE = "auto_scanner_paper_state.json"

INITIAL_USDT = 17.0
PAPER_FEE = 0.001

MAX_POSITIONS = 2
MAX_PER_TRADE = 5.5

MAX_MARKETS = 30
MIN_24H_VOLUME = 10000

HISTORY_LIMIT = 24
TREND_PERIOD = 12
SHORT_PERIOD = 3

BUY_THRESHOLD = 0.001
TAKE_PROFIT = 0.015
STOP_LOSS = 0.015

# جلوگیری از خرید مجدد تا دو اسکن بعد از فروش
COOLDOWN_SCANS = 2

EXCLUDED_COINS = {
    "USDT", "USDC", "BUSD", "DAI", "TUSD",
    "FDUSD", "EUR", "TRY"
}


def now():
    return datetime.now(timezone.utc).isoformat()


def get_json(url):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Wallex-Paper-Scanner"}
    )

    with urllib.request.urlopen(request, timeout=25) as response:
        return json.loads(response.read())


def load_markets():
    data = get_json(API_URL)

    if not data.get("success", False):
        raise RuntimeError("Wallex market API returned an error")

    result = data.get("result", {})
    raw = result.get("symbols")

    if isinstance(raw, dict):
        markets = list(raw.values())
    elif isinstance(result.get("markets"), list):
        markets = result["markets"]
    else:
        raise ValueError("Unknown Wallex market response format")

    return markets


def market_info(market):
    stats = market.get("stats") or {}

    symbol = market.get("symbol", "")
    base = market.get("baseAsset", "")
    quote = market.get("quoteAsset", "")

    price = float(
        stats.get("lastPrice")
        or market.get("price")
        or 0
    )

    volume = float(stats.get("24h_quoteVolume") or 0)
    change = float(stats.get("24h_ch") or 0)

    return {
        "symbol": symbol,
        "base": base,
        "quote": quote,
        "price": price,
        "volume": volume,
        "change": change
    }


def new_state():
    return {
        "version": 2,
        "initial_usdt": INITIAL_USDT,
        "cash": INITIAL_USDT,
        "positions": {},
        "price_history": {},
        "trade_history": [],
        "scan_count": 0,
        "cooldowns": {}
    }


def load_state():
    if not os.path.exists(STATE_FILE):
        return new_state()

    with open(STATE_FILE, "r") as f:
        state = json.load(f)

    required = (
        "cash",
        "positions",
        "price_history",
        "trade_history"
    )

    for key in required:
        if key not in state:
            raise ValueError("Invalid scanner state: " + key)

    # افزودن تنظیمات جدید بدون پاک کردن اطلاعات قبلی
    state.setdefault("initial_usdt", INITIAL_USDT)
    state.setdefault("scan_count", 0)
    state.setdefault("cooldowns", {})

    return state


def save_state(state):
    temp_file = STATE_FILE + ".tmp"

    with open(temp_file, "w") as f:
        json.dump(state, f, indent=2)

    os.replace(temp_file, STATE_FILE)


def add_history(state, symbol, price):
    history = state["price_history"].setdefault(symbol, [])

    history.append({
        "time": now(),
        "price": price
    })

    state["price_history"][symbol] = history[-HISTORY_LIMIT:]


def get_signal(state, item):
    symbol = item["symbol"]
    history = state["price_history"].get(symbol, [])

    if len(history) < TREND_PERIOD:
        return "COLLECTING DATA", 0

    values = [x["price"] for x in history[-TREND_PERIOD:]]

    short_avg = sum(values[-SHORT_PERIOD:]) / SHORT_PERIOD
    long_avg = sum(values) / len(values)

    price = item["price"]
    change = item["change"]

    if (
        short_avg > long_avg * (1 + BUY_THRESHOLD)
        and price > long_avg
        and 0 < change < 8
    ):
        score = (short_avg / long_avg - 1) * 100
        return "BUY", score

    return "WAIT", 0


def sell_position(state, symbol, price, reason):
    position = state["positions"][symbol]

    quantity = position["quantity"]
    invested = position["invested"]

    proceeds = quantity * price * (1 - PAPER_FEE)
    profit = proceeds - invested

    state["cash"] += proceeds

    state["trade_history"].append({
        "time": now(),
        "symbol": symbol,
        "action": "PAPER SELL",
        "reason": reason,
        "price": price,
        "profit": profit
    })

    # جلوگیری از خرید مجدد فوری
    state["cooldowns"][symbol] = (
        state["scan_count"] + COOLDOWN_SCANS
    )

    del state["positions"][symbol]

    print(
        "PAPER SELL:",
        symbol,
        reason,
        "PROFIT:",
        round(profit, 4),
        "USDT"
    )


def buy_position(state, item):
    symbol = item["symbol"]
    price = item["price"]

    amount = min(MAX_PER_TRADE, state["cash"])

    if amount <= 0 or price <= 0:
        return

    quantity = amount * (1 - PAPER_FEE) / price

    state["cash"] -= amount

    state["positions"][symbol] = {
        "buy_price": price,
        "quantity": quantity,
        "invested": amount
    }

    state["trade_history"].append({
        "time": now(),
        "symbol": symbol,
        "action": "PAPER BUY",
        "price": price,
        "invested": amount
    })

    print(
        "PAPER BUY:",
        symbol,
        "PRICE:",
        price,
        "COST:",
        round(amount, 4),
        "USDT"
    )


def calculate_realized_profit(state):
    total = 0

    for trade in state["trade_history"]:
        if trade.get("action") == "PAPER SELL":
            total += float(trade.get("profit", 0))

    return total


def main():
    print("WALLEX AUTO SCANNER")
    print("PAPER ONLY - NO REAL ORDERS")
    print("--------------------------------")

    markets = load_markets()

    all_usdt = {}
    candidates = []

    for market in markets:
        try:
            item = market_info(market)

            if item["quote"] != "USDT":
                continue

            if item["base"] in EXCLUDED_COINS:
                continue

            if item["price"] <= 0:
                continue

            all_usdt[item["symbol"]] = item

            if item["volume"] >= MIN_24H_VOLUME:
                candidates.append(item)

        except (ValueError, TypeError):
            continue

    candidates.sort(
        key=lambda x: x["volume"],
        reverse=True
    )

    candidates = candidates[:MAX_MARKETS]

    if not candidates:
        raise RuntimeError("No eligible USDT markets found")

    state = load_state()

    # شمارنده اسکن
    state["scan_count"] += 1
    current_scan = state["scan_count"]

    sold_this_run = set()

    # به‌روزرسانی تاریخچه قیمت
    for item in candidates:
        add_history(
            state,
            item["symbol"],
            item["price"]
        )

    candidate_symbols = {
        x["symbol"] for x in candidates
    }

    for symbol in list(state["positions"]):
        if symbol in all_usdt and symbol not in candidate_symbols:
            add_history(
                state,
                symbol,
                all_usdt[symbol]["price"]
            )

    print("SCAN NUMBER:", current_scan)
    print("MARKETS SCANNED:", len(candidates))
    print("--------------------------------")

    # بررسی موقعیت‌های باز
    for symbol in list(state["positions"]):
        item = all_usdt.get(symbol)

        if item is None:
            print("NO CURRENT PRICE:", symbol)
            continue

        position = state["positions"][symbol]
        buy_price = position["buy_price"]
        current_price = item["price"]

        change = (current_price / buy_price) - 1

        if change >= TAKE_PROFIT:
            sell_position(
                state, symbol, current_price, "TAKE PROFIT"
            )
            sold_this_run.add(symbol)

        elif change <= -STOP_LOSS:
            sell_position(
                state, symbol, current_price, "STOP LOSS"
            )
            sold_this_run.add(symbol)

    # بررسی فرصت‌های خرید
    opportunities = []

    print("--------------------------------")
    print("SCANNING SIGNALS")

    for item in candidates:
        signal, score = get_signal(state, item)

        print(
            item["symbol"],
            "PRICE:",
            item["price"],
            "24H:",
            item["change"],
            "SIGNAL:",
            signal
        )

        if signal == "BUY":
            opportunities.append((score, item))

    opportunities.sort(
        key=lambda x: x[0],
        reverse=True
    )

    # خرید فقط بهترین فرصت‌ها
    for score, item in opportunities:
        symbol = item["symbol"]

        if len(state["positions"]) >= MAX_POSITIONS:
            break

        if symbol in state["positions"]:
            continue

        # جلوگیری از خرید مجدد در همین اجرا
        if symbol in sold_this_run:
            continue

        # جلوگیری از خرید تا پایان دوره توقف
        cooldown_until = state["cooldowns"].get(symbol, 0)

        if current_scan <= cooldown_until:
            print("COOLDOWN:", symbol)
            continue

        if state["cash"] < 1:
            break

        buy_position(state, item)

    # پاکسازی دوره‌های توقف تمام‌شده
    state["cooldowns"] = {
        symbol: until
        for symbol, until in state["cooldowns"].items()
        if current_scan <= until
    }

    # محاسبه ارزش کل سبد
    total_value = state["cash"]

    for symbol, position in state["positions"].items():
        item = all_usdt.get(symbol)

        if item:
            total_value += (
                position["quantity"]
                * item["price"]
                * (1 - PAPER_FEE)
            )
        else:
            # اگر قیمت فعلی در دسترس نبود،
            # ارزش موقعیت با قیمت خرید محاسبه می‌شود.
            total_value += (
                position["quantity"]
                * position["buy_price"]
                * (1 - PAPER_FEE)
            )

    initial = state["initial_usdt"]

    # سود کل شامل سود معاملات بسته و ارزش فعلی موقعیت‌های باز است
    total_profit = total_value - initial

    # فقط سود و زیان معاملات بسته‌شده
    realized_profit = calculate_realized_profit(state)

    print("--------------------------------")
    print("CASH:", round(state["cash"], 4), "USDT")
    print("OPEN POSITIONS:", len(state["positions"]))
    print("TOTAL VALUE:", round(total_value, 4), "USDT")
    print("REALIZED P/L:", round(realized_profit, 4), "USDT")
    print("TOTAL P/L:", round(total_profit, 4), "USDT")
    print("--------------------------------")
    print("PAPER ONLY - NO REAL ORDERS")

    save_state(state)


if __name__ == "__main__":
    main()
