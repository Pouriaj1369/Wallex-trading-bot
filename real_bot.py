
import json
import urllib.request
import urllib.error
import time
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
    # Public market data only. Retry transient network/server failures, but
    # never use cached prices or continue with an incomplete response.
    attempts = 5
    delays = (2, 4, 8, 16)
    last_error = None

    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(
            MARKET_URL,
            headers={
                "User-Agent": "Wallex-Safe-Market-Test",
                "Accept": "application/json",
                "Connection": "close",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                data = json.loads(response.read().decode("utf-8"))

            if not isinstance(data, dict) or data.get("success") is not True:
                raise RuntimeError("Wallex market endpoint returned an invalid response")
            result = data.get("result")
            symbols = result.get("symbols") if isinstance(result, dict) else None
            if not isinstance(symbols, dict) or not symbols:
                raise RuntimeError("Wallex market response contains no valid symbols")
            break
        except urllib.error.HTTPError as exc:
            last_error = exc
            retryable = exc.code in (408, 425, 429) or 500 <= exc.code <= 599
            if not retryable:
                raise RuntimeError(
                    f"Wallex market request rejected with HTTP {exc.code}"
                ) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last_error = exc
        except (json.JSONDecodeError, RuntimeError):
            # Invalid JSON/schema is not a transient network failure.
            raise

        if attempt < attempts:
            delay = delays[attempt - 1]
            print(
                f"MARKET CONNECTION RETRY {attempt}/{attempts}; "
                f"waiting {delay}s: {last_error}",
                flush=True,
            )
            time.sleep(delay)
    else:
        raise RuntimeError(
            f"Wallex public market endpoint unavailable after {attempts} attempts: "
            f"{last_error}"
        ) from last_error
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
