
import json
import time
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone

# ==========================================
# WALLEX AUTO TRADER V4
# PAPER ONLY - NO REAL ORDERS
# ==========================================

API_URL = "https://api.wallex.ir/v1/markets"
STATE_FILE = Path("auto_trader_v4_state.json")

INITIAL_TMN = 1_500_000.0
INITIAL_USDT = 0.00425

# Keep V4 paper risk limits aligned with risk_config.json.
MAX_ORDER_TMN = 25_000.0
MAX_POSITIONS = 1
MAX_DAILY_LOSS_TMN = 20_000.0
TOTAL_DRAWDOWN_ENTRY_PAUSE_TMN = 45_000.0
MAX_TOTAL_DRAWDOWN_TMN = 75_000.0

STOP_LOSS = 0.015
# A 15-minute scan cannot guarantee fills during fast price gaps.
STOP_GAP_LOCK_MULTIPLE = 1.5
TAKE_PROFIT = 0.02
PAPER_FEE = 0.001

COOLDOWN_SCANS = 4

MIN_VOLUME_TMN = 500_000_000
MIN_VOLUME_USDT = 10_000

MIN_24H_CHANGE = 0.5
MAX_24H_CHANGE = 8.0
# Require a modest, sustained move across three timed observations.
MIN_TREND_RISE = 0.001
MAX_TREND_RISE = 0.01
MAX_SINGLE_SCAN_RISE = 0.005
MIN_ENTRY_24H_CHANGE = 0.2
MAX_ENTRY_24H_CHANGE = 5.0
MIN_OBSERVATION_GAP_SECONDS = 300
MAX_OBSERVATION_GAP_SECONDS = 2700

EXCLUDED = {"USDT", "USDC", "DAI", "EUR", "TRY"}


def now():
    return datetime.now(timezone.utc)


def today():
    return now().date().isoformat()


def new_state():
    return {
        "version": 4,
        "initial_tmn": INITIAL_TMN,
        "cash_tmn": INITIAL_TMN,
        "cash_usdt": INITIAL_USDT,
        "positions": {},
        "trade_history": [],
        "cooldowns": {},
        "previous_prices": {},
        "entry_observations": {},
        "scan_number": 0,
        "daily_date": today(),
        "daily_start_tmn": INITIAL_TMN,
        "risk_lock": False,
        "price_data_incomplete": False
    }


def load_state():
    if not STATE_FILE.exists():
        return new_state()

    with STATE_FILE.open("r", encoding="utf-8") as f:
        state = json.load(f)

    if state.get("version") != 4:
        raise RuntimeError(
            "Invalid V4 state file. Do not reuse V3 state."
        )

    state.setdefault("positions", {})
    state.setdefault("trade_history", [])
    state.setdefault("cooldowns", {})
    state.setdefault("previous_prices", {})
    state.setdefault("entry_observations", {})
    state.setdefault("scan_number", 0)
    state.setdefault("risk_lock", False)
    state.setdefault("price_data_incomplete", False)

    return state


def save_state(state):
    temp = STATE_FILE.with_suffix(".tmp")

    with temp.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

    temp.replace(STATE_FILE)


def get_markets():
    """Fetch public market metadata with bounded retries; never use stale prices."""
    attempts = 5
    delays = (3, 6, 12, 24)
    last_error = None

    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(
            API_URL,
            headers={
                "User-Agent": "Wallex-Paper-Trader-V4",
                "Accept": "application/json",
                "Connection": "close",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.loads(response.read().decode("utf-8"))

            if not isinstance(data, dict) or data.get("success") is not True:
                raise RuntimeError("Wallex market endpoint returned an invalid response")
            result = data.get("result")
            symbols = result.get("symbols") if isinstance(result, dict) else None
            if not isinstance(symbols, dict) or not symbols:
                raise RuntimeError("Wallex market response contains no valid symbols")
            print(f"MARKET DATA FETCH OK on attempt {attempt}/{attempts}")
            return symbols
        except urllib.error.HTTPError as exc:
            last_error = exc
            retryable = exc.code in (408, 425, 429) or 500 <= exc.code <= 599
            if not retryable:
                raise RuntimeError(f"Wallex market request rejected with HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last_error = exc
        except (json.JSONDecodeError, RuntimeError):
            raise

        if attempt < attempts:
            delay = delays[attempt - 1]
            print(f"MARKET CONNECTION RETRY {attempt}/{attempts}; waiting {delay}s: {last_error}", flush=True)
            time.sleep(delay)

    raise RuntimeError(f"Wallex market endpoint unavailable after {attempts} attempts: {last_error}") from last_error


def should_skip_locked_scan(state):
    """A breached, manually locked paper ledger is immutable until reviewed."""
    return state.get("risk_lock") is True


def apply_market_data_failure(state, error):
    """Freeze entries when a current market snapshot cannot be obtained."""
    state["risk_lock"] = True
    state["price_data_incomplete"] = True
    state["last_market_error"] = str(error)[:500]
    return state


def parse_market(symbol, item):
    if symbol.endswith("TMN"):
        quote = "TMN"
        base = symbol[:-3]
        minimum_volume = MIN_VOLUME_TMN

    elif symbol.endswith("USDT"):
        quote = "USDT"
        base = symbol[:-4]
        minimum_volume = MIN_VOLUME_USDT

    else:
        return None

    if base in EXCLUDED:
        return None

    stats = item.get("stats") or {}

    try:
        price = float(stats.get("lastPrice") or 0)
        change = float(stats.get("24h_ch") or 0)
        volume = float(stats.get("24h_quoteVolume") or 0)
    except (TypeError, ValueError):
        return None

    if price <= 0 or volume < minimum_volume:
        return None

    return {
        "symbol": symbol,
        "price": price,
        "change": change,
        "volume": volume,
        "quote": quote
    }


def missing_position_prices(positions, prices):
    """Return held markets without a valid current mark."""
    return sorted(
        symbol for symbol in positions
        if symbol not in prices or prices.get(symbol, 0) <= 0
    )


def apply_price_data_guard(state, prices):
    """Fail closed if any open position cannot be marked to market."""
    missing = missing_position_prices(state.get("positions", {}), prices)
    if missing:
        state["price_data_incomplete"] = True
        state["risk_lock"] = True
    return missing


def build_entry_candidates(parsed, state, scan_time=None):
    """Require three timed, monotonic observations; reject stale or spike-like moves."""
    scan_time = scan_time or now()
    observations = state.setdefault("entry_observations", {})
    candidates = []

    for symbol, market in parsed.items():
        if market.get("quote") != "TMN":
            continue

        change = market.get("change", 0)
        if not (MIN_ENTRY_24H_CHANGE <= change <= MAX_ENTRY_24H_CHANGE):
            observations.pop(symbol, None)
            continue

        price = market.get("price", 0)
        if price <= 0:
            observations.pop(symbol, None)
            continue

        history = observations.get(symbol, [])
        valid_history = []
        for point in history[-2:]:
            try:
                point_time = datetime.fromisoformat(point["time"])
                point_price = float(point["price"])
                age = (scan_time - point_time).total_seconds()
                if point_price > 0 and 0 < age <= MAX_OBSERVATION_GAP_SECONDS:
                    valid_history.append({"time": point_time.isoformat(), "price": point_price})
            except (KeyError, TypeError, ValueError):
                continue

        if valid_history:
            last_time = datetime.fromisoformat(valid_history[-1]["time"])
            gap = (scan_time - last_time).total_seconds()
            if gap < MIN_OBSERVATION_GAP_SECONDS:
                observations[symbol] = valid_history
                continue
            if gap > MAX_OBSERVATION_GAP_SECONDS:
                valid_history = []

        valid_history.append({"time": scan_time.isoformat(), "price": price})
        observations[symbol] = valid_history[-3:]

        if len(valid_history) < 3:
            continue

        points = valid_history[-3:]
        prices = [point["price"] for point in points]
        gaps = [
            (datetime.fromisoformat(points[i]["time"]) -
             datetime.fromisoformat(points[i - 1]["time"])).total_seconds()
            for i in (1, 2)
        ]
        if any(g < MIN_OBSERVATION_GAP_SECONDS or g > MAX_OBSERVATION_GAP_SECONDS for g in gaps):
            continue
        if not (prices[0] < prices[1] < prices[2]):
            continue

        total_rise = prices[2] / prices[0] - 1
        last_rise = prices[2] / prices[1] - 1
        if not (MIN_TREND_RISE <= total_rise <= MAX_TREND_RISE):
            continue
        if last_rise > MAX_SINGLE_SCAN_RISE:
            continue

        candidate = dict(market)
        candidate["trend_rise"] = total_rise
        candidates.append(candidate)

    candidates.sort(key=lambda item: (item["trend_rise"], item["volume"]), reverse=True)
    return candidates


def equity_tmn(state, prices):
    total = state["cash_tmn"]

    for symbol, position in state["positions"].items():
        if position["quote"] == "TMN":
            price = prices.get(
                symbol,
                position["buy_price"]
            )

            total += position["quantity"] * price

    return total


def reset_daily(state, prices):
    if state.get("daily_date") != today():
        state["daily_date"] = today()
        state["daily_start_tmn"] = equity_tmn(
            state, prices
        )


def stop_gap_exceeded(net_return, stop_loss=STOP_LOSS):
    """Flag a stop fill materially beyond the configured net-loss threshold."""
    return net_return <= -(stop_loss * STOP_GAP_LOCK_MULTIPLE)


def close_position(state, symbol, price, reason, observed_net_return=None, gap_exceeded=False):
    position = state["positions"][symbol]

    proceeds = (
        position["quantity"] * price * (1 - PAPER_FEE)
    )

    profit = proceeds - position["cost_tmn"]

    entry_fee = position["cost_tmn"] * PAPER_FEE
    exit_fee = (
        position["quantity"] * price * PAPER_FEE
    )

    net_percent = (
        profit / position["cost_tmn"] * 100
    )

    state["cash_tmn"] += proceeds

    state["trade_history"].append({
        "symbol": symbol,
        "action": "PAPER_SELL",
        "price": price,
        "profit_tmn": round(profit, 2),
        "net_percent": round(net_percent, 3),
        "entry_fee_tmn": round(entry_fee, 2),
        "exit_fee_tmn": round(exit_fee, 2),
        "reason": reason,
        "observed_net_return_pct": round(observed_net_return * 100, 3) if observed_net_return is not None else None,
        "stop_gap_exceeded": bool(gap_exceeded),
        "time": now().isoformat()
    })

    del state["positions"][symbol]

    # جلوگیری از خرید مجدد برای چهار اسکن کامل
    state["cooldowns"][symbol] = (
        state["scan_number"] + COOLDOWN_SCANS
    )

    print(
        f"PAPER SELL: {symbol} | "
        f"Profit: {profit:.2f} TMN | "
        f"Return: {net_percent:.2f}% | {reason}"
    )


def main():
    print("=" * 45)
    print("WALLEX AUTO TRADER V4")
    print("PAPER ONLY - NO REAL ORDERS")
    print("=" * 45)

    state = load_state()
    if should_skip_locked_scan(state):
        print("RISK LOCK ACTIVE - preserving paper ledger; manual review required")
        print("NO MARKET REQUESTS, NO PAPER ORDERS, NO STATE MUTATION")
        print("REAL TRADING: DISABLED")
        return

    state["scan_number"] += 1
    try:
        markets = get_markets()
    except Exception as error:
        apply_market_data_failure(state, error)
        save_state(state)
        print("MARKET DATA UNAVAILABLE - RISK LOCK ACTIVATED; NO NEW ENTRIES")
        print("ERROR:", str(error))
        raise

    parsed = {}
    prices = {}

    for symbol, item in markets.items():
        market = parse_market(symbol, item)

        if market:
            parsed[symbol] = market
            prices[symbol] = market["price"]

    print("SCAN:", state["scan_number"])
    print("TOTAL MARKETS:", len(markets))
    print("VALID MARKETS:", len(parsed))

    # Fail closed when any held market has no valid current price.
    missing_prices = apply_price_data_guard(state, prices)
    if missing_prices:
        print("MISSING POSITION PRICES:", missing_prices)
        print("PRICE DATA INCOMPLETE - RISK LOCKED; NO NEW ENTRIES")

    # Do not reset the daily baseline using incomplete marks.
    if not missing_prices:
        reset_daily(state, prices)

    # حذف دوره‌های انتظار منقضی‌شده
    for symbol, until_scan in list(
        state["cooldowns"].items()
    ):
        if state["scan_number"] > until_scan:
            del state["cooldowns"][symbol]

    # بررسی حد سود و حد ضرر با احتساب کارمزد
    for symbol in list(state["positions"]):
        if symbol not in prices:
            continue

        position = state["positions"][symbol]
        price = prices[symbol]

        estimated_proceeds = (
            position["quantity"] * price * (1 - PAPER_FEE)
        )

        net_return = (
            estimated_proceeds / position["cost_tmn"]
        ) - 1

        if net_return <= -STOP_LOSS:
            gap_exceeded = stop_gap_exceeded(net_return)
            close_position(
                state, symbol, price, "STOP_LOSS",
                observed_net_return=net_return,
                gap_exceeded=gap_exceeded
            )
            if gap_exceeded:
                state["risk_lock"] = True
                print("STOP GAP BREACH:", symbol, "| observed net return:", round(net_return * 100, 3), "% | entry lock activated")

        elif net_return >= TAKE_PROFIT:
            close_position(
                state, symbol, price, "TAKE_PROFIT"
            )

    equity = equity_tmn(state, prices)

    # Portfolio-level drawdown guard, independent of the daily loss limit.
    total_drawdown = max(
        0,
        state["initial_tmn"] - equity
    )
    if total_drawdown >= MAX_TOTAL_DRAWDOWN_TMN:
        state["risk_lock"] = True

    daily_loss = (
        state["daily_start_tmn"] - equity
    )

    daily_loss = max(0, daily_loss)

    print("CASH:", round(state["cash_tmn"], 2))
    print("POSITIONS:", len(state["positions"]))
    print("EQUITY:", round(equity, 2))
    print("DAILY LOSS:", round(daily_loss, 2))
    print("TOTAL DRAWDOWN:", round(total_drawdown, 2))
    print("RISK LOCK:", state["risk_lock"])
    print("STOP GAP LOCK MULTIPLE:", STOP_GAP_LOCK_MULTIPLE)
    print("PRICE DATA INCOMPLETE:", state["price_data_incomplete"])
    print("COOLDOWNS:", state["cooldowns"])

    # Three-observation confirmation replaces the old one-scan momentum chase.
    candidates = build_entry_candidates(parsed, state)

    print("ENTRY CANDIDATES:", len(candidates))

    for market in candidates[:10]:
        print(
            market["symbol"],
            market["price"],
            market["change"]
        )

    # توقف خرید در صورت رسیدن به سقف زیان
    if state["risk_lock"]:
        print("MAX TOTAL DRAWDOWN - RISK LOCKED; NO NEW ENTRIES")

    elif total_drawdown >= TOTAL_DRAWDOWN_ENTRY_PAUSE_TMN:
        print("TOTAL DRAWDOWN PAUSE - NO NEW ENTRIES")

    elif daily_loss >= MAX_DAILY_LOSS_TMN:
        print("DAILY LOSS LIMIT - BUYING STOPPED")

    else:
        # خرید آزمایشی
        for market in candidates:
            if len(state["positions"]) >= MAX_POSITIONS:
                break

            symbol = market["symbol"]

            if symbol in state["positions"]:
                continue

            until_scan = state["cooldowns"].get(symbol)

            if (
                until_scan is not None
                and state["scan_number"] <= until_scan
            ):
                print("COOLDOWN:", symbol)
                continue

            # کنترل مجدد سقف زیان
            current_equity = equity_tmn(state, prices)

            current_loss = max(
                0,
                state["daily_start_tmn"] - current_equity
            )

            current_total_drawdown = max(
                0,
                state["initial_tmn"] - current_equity
            )

            if current_total_drawdown >= TOTAL_DRAWDOWN_ENTRY_PAUSE_TMN:
                print("TOTAL DRAWDOWN PAUSE - NO NEW ENTRIES")
                break

            if current_loss >= MAX_DAILY_LOSS_TMN:
                print("DAILY LOSS LIMIT - BUYING STOPPED")
                break

            amount = min(
                MAX_ORDER_TMN,
                state["cash_tmn"]
            )

            if amount < 10_000:
                break

            price = market["price"]

            quantity = (
                amount * (1 - PAPER_FEE) / price
            )

            state["cash_tmn"] -= amount

            state["positions"][symbol] = {
                "buy_price": price,
                "quantity": quantity,
                "cost_tmn": amount,
                "quote": "TMN",
                "time": now().isoformat()
            }

            state["trade_history"].append({
                "symbol": symbol,
                "action": "PAPER_BUY",
                "price": price,
                "cost_tmn": amount,
                "entry_fee_tmn": round(
                    amount * PAPER_FEE, 2
                ),
                "time": now().isoformat()
            })

            print(
                f"PAPER BUY: {symbol} | "
                f"Price: {price} | "
                f"Cost: {amount:.2f}"
            )

    # ذخیره قیمت‌ها برای تأیید روند در اسکن بعدی
    state["previous_prices"] = prices

    print("--------------------------------")
    print("USDT MARKETS: WATCH ONLY")
    print("REAL TRADING: DISABLED")
    print("WITHDRAWALS: NOT USED")
    print("TIME:", now().isoformat())

    save_state(state)
    print("STATE SAVED")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("ERROR:", str(error))
        raise
