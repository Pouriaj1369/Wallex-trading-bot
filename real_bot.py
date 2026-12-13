
import json
from pathlib import Path
from datetime import datetime

CONFIG_FILE = Path("risk_config.json")


def main():
    print("WALLEX BOT - SAFE MODE")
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
        "stop_loss_percent",
        "withdrawals_enabled",
        "require_manual_approval",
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

    print("Capital:", config["initial_capital_tmn"], "TMN")
    print("Maximum order:", config["max_order_tmn"], "TMN")
    print("Daily loss limit:", config["max_daily_loss_tmn"], "TMN")
    print("Maximum positions:", config["max_open_positions"])
    print("Trading: DISABLED")
    print("Withdrawals: DISABLED")
    print("Emergency stop: ON")
    print("--------------------------------")
    print("SAFE MODE CHECK: SUCCESS")
    print("TIME:", datetime.now().isoformat())


if __name__ == "__main__":
    main()
