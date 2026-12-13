
import json
import os
import urllib.request
import urllib.error
from datetime import datetime

def get_balances():
    api_key = os.environ.get("WALLEX_API_KEY")

    if not api_key:
        raise RuntimeError("WALLEX_API_KEY is missing")

    url = "https://api.wallex.ir/v1/account/balances"

    request = urllib.request.Request(
        url,
        headers={
            "X-API-Key": api_key,
            "User-Agent": "Wallex-Balance-Test"
        },
        method="GET"
    )

    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))

    if not data.get("success"):
        raise RuntimeError("Wallex did not confirm success")

    return data.get("result", {}).get("balances", {})


def main():
    print("WALLEX BALANCE TEST")
    print("READ ONLY - NO TRADES")
    print("--------------------------------")

    balances = get_balances()

    for symbol, item in balances.items():
        value = item.get("value", "0")
        locked = item.get("locked", "0")

        if float(value) != 0 or float(locked) != 0:
            print(f"{symbol}: {value} | Locked: {locked}")

    print("--------------------------------")
    print("BALANCE READ SUCCESS")
    print("TIME:", datetime.now().isoformat())
    print("TRADING: DISABLED")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("ERROR:", str(error))
        raise
