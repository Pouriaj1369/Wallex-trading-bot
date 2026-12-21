
import json
import os
import urllib.request
import urllib.error
from datetime import datetime, timezone

API_URL = "https://api.wallex.ir/v1/account/balances"

def main():
    api_key = os.environ.get("WALLEX_API_KEY")

    if not api_key:
        raise RuntimeError("API key not found in environment")

    request = urllib.request.Request(
        API_URL,
        headers={
            "X-API-Key": api_key,
            "Accept": "application/json",
            "User-Agent": "Wallex-ReadOnly-Test"
        },
        method="GET"
    )

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise RuntimeError(
            f"Wallex API HTTP error: {error.code}"
        ) from None

    if not data.get("success"):
        raise RuntimeError("Wallex balance request was unsuccessful")

    balances = data.get("result", {}).get("balances", {})

    print("WALLEX ACCOUNT TEST")
    print("READ ONLY - NO ORDERS")
    print("--------------------------------")

    for asset, item in balances.items():
        value = item.get("value", "0")
        locked = item.get("locked", "0")
        print(f"{asset}: total={value} | locked={locked}")

    print("--------------------------------")
    print("BALANCE READ: SUCCESS")
    print("TIME:", datetime.now(timezone.utc).isoformat())

if __name__ == "__main__":
    main()
