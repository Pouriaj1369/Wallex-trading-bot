
import json
import urllib.request
import urllib.error

URL = "https://api.wallex.ir/v1/markets"


def safe_number(value):
    try:
        if value in (None, "", "-"):
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def main():
    request = urllib.request.Request(
        URL,
        headers={
            "Accept": "application/json",
            "User-Agent": "Wallex-Market-Rules-Test"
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

    except Exception as error:
        raise RuntimeError(
            f"Connection error: {error}"
        ) from None

    if not data.get("success"):
        raise RuntimeError("Market request failed")

    symbols = data.get("result", {}).get("symbols", {})

    if not symbols:
        raise RuntimeError("No markets found")

    markets = []

    for symbol, item in symbols.items():
        stats = item.get("stats", {})

        markets.append({
            "symbol": symbol,
            "quote": item.get("quoteAsset"),
            "minQty": item.get("minQty"),
            "maxQty": item.get("maxQty"),
            "minNotional": item.get("minNotional"),
            "stepSize": item.get("stepSize"),
            "tickSize": item.get("tickSize"),
            "volume": stats.get("24h_quoteVolume", 0)
        })

    markets.sort(
        key=lambda x: safe_number(x["volume"]),
        reverse=True
    )

    print("WALLEX MARKET RULES TEST")
    print("READ ONLY - NO ORDERS")
    print("--------------------------------")

    print("TOTAL MARKETS:", len(markets))

    print("\nTOP 25 MARKETS BY 24H QUOTE VOLUME")

    for item in markets[:25]:
        print(
            item["symbol"],
            "| MIN QTY:", item["minQty"],
            "| MIN VALUE:", item["minNotional"],
            "| MAX QTY:", item["maxQty"],
            "| QTY STEP:", item["stepSize"],
            "| PRICE TICK:", item["tickSize"],
            "| VOLUME:", item["volume"]
        )

    required_fields = (
        "minQty",
        "minNotional",
        "stepSize",
        "tickSize"
    )

    missing = [
        item["symbol"]
        for item in markets
        if any(item[key] is None for key in required_fields)
    ]

    print("\nMARKETS WITH MISSING RULES:", len(missing))

    if missing:
        print("MISSING:", missing[:30])

    print("--------------------------------")
    print("MARKET RULES TEST: SUCCESS")
    print("READ ONLY - NO ORDERS")


if __name__ == "__main__":
    main()
