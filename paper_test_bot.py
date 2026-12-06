
def get_prices():
    url = "https://api.wallex.ir/v1/markets"
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0"}
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))

    symbols = data.get("result", {}).get("symbols", {})
    prices = {}

    for coin in COINS:
        market = symbols.get(coin + "USDT")

        if market:
            price = market.get("stats", {}).get("lastPrice")
            if price is not None:
                prices[coin] = float(price)

    missing = [coin for coin in COINS if coin not in prices]

    if missing:
        raise RuntimeError(
            "Missing prices: " + ", ".join(missing)
        )

    return prices
