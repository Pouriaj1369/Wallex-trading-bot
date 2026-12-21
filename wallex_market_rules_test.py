
import json
import urllib.request

URL = "https://api.wallex.ir/v1/markets"

def main():
    request = urllib.request.Request(
        URL,
        headers={"Accept": "application/json"},
        method="GET"
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))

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
        key=lambda x: float(x["volume"] or 0),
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
            "| QTY DECIMALS:", item["stepSize"],
            "| PRICE DECIMALS:", item["tickSize"]
        )

    missing = [
        item["symbol"] for item in markets
        if any(item[k] is None for k in (
            "minQty", "minNotional", "stepSize", "tickSize"
        ))
    ]

    print("\nMARKETS WITH MISSING RULES:", len(missing))
    if missing:
        print(missing[:30])

    print("--------------------------------")
    print("MARKET RULES TEST: SUCCESS")
    print("READ ONLY - NO ORDERS")

if __name__ == "__main__":
    main()
