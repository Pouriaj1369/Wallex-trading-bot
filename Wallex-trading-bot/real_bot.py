
import json
import urllib.request
from datetime import datetime

COINS = ["BTC", "ETH", "XRP"]

def get_prices():
    url = "https://api.wallex.ir/v1/markets"

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0"}
    )

    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))

    symbols = data.get("result", {}).get("symbols", {})

    prices = {}

    for coin in COINS:
        market = symbols.get(coin + "USDT")

        if not market:
            raise RuntimeError(f"Market not found: {coin}")

        prices[coin] = float(
            market["stats"]["lastPrice"]
        )

    return prices


def main():
    print("WALLEX REAL BOT - CONNECTION TEST")
    print("NO REAL ORDERS")
    print("--------------------------------")

    prices = get_prices()

    for coin, price in prices.items():
        print(f"{coin}: {price}")

    print("--------------------------------")
    print("Connection: SUCCESS")
    print("Time:", datetime.now().isoformat())
    print("TRADING: DISABLED")
    print("NO MONEY USED")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("ERROR:", error)
        raise
