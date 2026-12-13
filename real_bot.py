
import json
import urllib.request
from pathlib import Path
from datetime import datetime

CONFIG_FILE = Path("risk_config.json")
MARKET_URL = "https://api.wallex.ir/v1/markets"

TARGETS = {
    "BTCTMN": "Bitcoin",
    "ETHTMN": "Ethereum",
    "XRPTMN": "XRP"
}


def check_safety():
    with CONFIG_FILE.open("r", encoding="utf-8") as file:
        config = json.load(file)

    required = [
        "trading_enabled", "initial_capital_tmn",
        "max_order_tmn", "max_daily_loss_tmn",
        "max_open_positions", "stop_loss_percent",
        "withdrawals_enabled", "require_manual_approval",
        "emergency_stop"
    ]

    for item in required:
        if item not in config:
            raise RuntimeError(f"Missing setting: {item}")

    if config["trading_enabled"]:
        raise RuntimeError("Trading must remain disabled")
    if not config["emergency_stop"]:
        raise RuntimeError("Emergency stop must remain ON")
    if config["withdrawals_enabled"]:
        raise RuntimeError("Withdrawals must remain disabled")
    if not config["require_manual_approval"]:
        raise RuntimeError("Manual approval must remain enabled")
    if config["initial_capital_tmn"] != 1500000:
        raise RuntimeError("Capital limit mismatch")
    if not 0 < config["max_order_tmn"] <= 250000:
        raise RuntimeError("Invalid maximum order")
    if not 0 < config["max_daily_loss_tmn"] <= 50000:
        raise RuntimeError("Invalid daily loss limit")
    if not 1 <= config["max_open_positions"] <= 2:
        raise RuntimeError("Invalid open positions limit")
    if not 0 < config["stop_loss_percent"] <= 1.5:
        raise RuntimeError("Invalid stop loss")

    print("SAFETY CHECK: SUCCESS")
    print("Trading: DISABLED")
    print("Withdrawals: DISABLED")
    print("Emergency stop: ON")


def read_market_prices():
    request = urllib.request.Request(
        MARKET_URL,
        headers={"User-Agent": "Wallex-Safe-Market-Test"},
        method="GET"
    )

    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))

    if not data.get("success"):
        raise RuntimeError("Wallex market request failed")

    symbols = data.get("result", {}).get("symbols", {})
    found = 0

    print("--------------------------------")
    print("WALLEX MARKET PRICES - READ ONLY")

    for symbol, name in TARGETS.items():
        market = symbols.get(symbol)

        if not market:
            print(name, ": MARKET NOT FOUND")
            continue

        stats = market.get("stats", {})
        price = stats.get("lastPrice")

        if price is None:
            print(name, ": PRICE NOT AVAILABLE")
            continue

        change = stats.get("24h_ch", "N/A")
        print(f"{name} ({symbol}): {price} TMN | 24h change: {change}%")
        found += 1

    if found == 0:
        raise RuntimeError("No target market prices were found")

    print("--------------------------------")
    print("READ ONLY - NO ORDERS")


def main():
    print("WALLEX BOT - SAFE MARKET TEST")
    print("--------------------------------")

    if not CONFIG_FILE.exists():
        raise RuntimeError("Risk config file missing")

    check_safety()
    read_market_prices()

    print("TIME:", datetime.now().isoformat())


if __name__ == "__main__":
    main()
