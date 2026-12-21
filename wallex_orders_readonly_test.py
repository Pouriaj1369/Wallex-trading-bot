
import os
import json
import urllib.request
import urllib.error

URL = "https://api.wallex.ir/v1/account/openOrders"

def main():
    key = os.environ.get("WALLEX_API_KEY")
    if not key:
        raise RuntimeError("API key not found")

    request = urllib.request.Request(
        URL,
        headers={
            "X-API-Key": key,
            "Accept": "application/json"
        },
        method="GET"
    )

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"HTTP error: {error.code}") from None

    if not data.get("success"):
        raise RuntimeError("Request failed")

    orders = data.get("result", {}).get("orders", [])

    print("WALLEX OPEN ORDERS TEST")
    print("READ ONLY - NO ORDERS CREATED")
    print("OPEN ORDERS:", len(orders))

    for order in orders:
        print(
            order.get("symbol"),
            order.get("side"),
            order.get("status")
        )

    print("TEST SUCCESS")

if __name__ == "__main__":
    main()
