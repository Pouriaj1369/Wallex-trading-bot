
import os
import json
import urllib.request
import urllib.error

URL = "https://api.wallex.ir/v1/account/fee"


def main():
    api_key = os.environ.get("WALLEX_API_KEY")

    if not api_key:
        raise RuntimeError("API key not found")

    request = urllib.request.Request(
        URL,
        headers={
            "X-API-Key": api_key,
            "Accept": "application/json",
            "User-Agent": "Wallex-Fee-ReadOnly-Test"
        },
        method="GET"
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(
                response.read().decode("utf-8")
            )

    except urllib.error.HTTPError as error:
        raise RuntimeError(
            f"Wallex HTTP error: {error.code}"
        ) from None

    if not data.get("success"):
        raise RuntimeError("Fee request failed")

    fees = data.get("result", {})

    if not isinstance(fees, dict) or not fees:
        raise RuntimeError("Fee data not found")

    print("WALLEX FEE TEST")
    print("READ ONLY - NO ORDERS")
    print("--------------------------------")

    print("TOTAL MARKETS:", len(fees))

    for symbol, item in list(fees.items())[:40]:
        maker = item.get("makerFeeRate")
        taker = item.get("takerFeeRate")
        volume = item.get("recent_days_sum")

        print(
            symbol,
            "| MAKER:", maker,
            "| TAKER:", taker,
            "| RECENT VOLUME:", volume
        )

    print("--------------------------------")
    print("FEE READ: SUCCESS")
    print("READ ONLY - NO ORDERS")


if __name__ == "__main__":
    main()
