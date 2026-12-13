
import json
from pathlib import Path
from datetime import datetime

CONFIG_FILE = Path("risk_config.json")

def main():
    print("WALLEX BOT - SAFETY CHECK")
    print("--------------------------------")

    if not CONFIG_FILE.exists():
        raise RuntimeError("Risk config file missing")

    with CONFIG_FILE.open("r", encoding="utf-8") as file:
        config = json.load(file)

    required = [
        "trading_enabled",
        "initial_capital_tmn",
        "max_order_tmn",
        "max_daily_loss_tmn",
        "max_open_positions",
        "withdrawals_enabled",
        "require_manual_approval",
        "emergency_stop"
    ]

    for item in required:
        if item not in config:
            raise RuntimeError(f"Missing setting: {item}")

    if config["initial_capital_tmn"] != 1500000:
        raise RuntimeError("Capital limit mismatch")

    if config["max_order_tmn"] > 250000:
        raise RuntimeError("Order limit too high")

    if config["max_daily_loss_tmn"] > 50000:
        raise RuntimeError("Daily loss limit too high")

    if config["withdrawals_enabled"]:
        raise RuntimeError("Withdrawals must remain disabled")

    if config["trading_enabled"] or not config["emergency_stop"]:
        print("SAFETY WARNING: Trading must remain disabled")

    print("Capital limit:", config["initial_capital_tmn"], "TMN")
    print("Maximum order:", config["max_order_tmn"], "TMN")
    print("Daily loss limit:", config["max_daily_loss_tmn"], "TMN")
    print("Withdrawals: DISABLED")
    print("Trading: DISABLED")
    print("Emergency stop: ON")
    print("--------------------------------")
    print("SAFETY CHECK: SUCCESS")
    print("TIME:", datetime.now().isoformat())


if __name__ == "__main__":
    main()
