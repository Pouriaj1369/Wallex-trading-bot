"""V28 synchronized shared-cash portfolio research. Research only; never places orders."""
import json
from datetime import datetime, timezone
from pathlib import Path
import auto_trader_v24 as v24

OUTPUT = Path("auto_trader_v28_portfolio_report.json")
FEE = 0.005
SLIPPAGE = 0.003
START_CASH = 100_000.0
RISK_FRACTION = 0.005
MAX_POSITION_FRACTION = 0.20
MAX_OPEN_POSITIONS = 4
MIN_MARKETS = 20


def simulate_portfolio(market_candles, cfg, fee=FEE, slippage=SLIPPAGE):
    """Run one candidate over synchronized markets with shared cash and conservative fills."""
    prepared = {}
    for symbol, candles in market_candles:
        if len(candles) < 200:
            continue
        split = int(len(candles) * 0.70)
        signals = v24.get_signal_series(candles, cfg)
        prepared[symbol] = {"candles": candles, "signals": signals, "split": split}

    events = {}
    for symbol, item in prepared.items():
        candles, signals, split = item["candles"], item["signals"], item["split"]
        for i in range(max(split, 60), len(candles) - 1):
            t = candles[i + 1]["t"]
            events.setdefault(t, []).append((symbol, i + 1, bool(signals[i])))

    cash = START_CASH
    positions = {}
    trades = []
    peak = START_CASH
    max_dd = 0.0
    marks = {s: None for s in prepared}

    for timestamp in sorted(events):
        todays = sorted(events[timestamp], key=lambda x: x[0])
        bars = {s: prepared[s]["candles"][idx] for s, idx, _ in todays}

        # Conservative OHLC ordering: if stop and target both touch, stop is filled first.
        for symbol in list(positions):
            if symbol not in bars:
                continue
            p = positions[symbol]
            bar = bars[symbol]
            p["age"] += 1
            exit_raw, reason = None, None
            if bar["o"] <= p["stop"]:
                exit_raw, reason = bar["o"], "GAP_STOP"
            elif bar["l"] <= p["stop"]:
                exit_raw, reason = p["stop"], "STOP"
            elif p["target"] is not None and bar["o"] >= p["target"]:
                exit_raw, reason = bar["o"], "GAP_TARGET"
            elif p["target"] is not None and bar["h"] >= p["target"]:
                exit_raw, reason = p["target"], "TARGET"
            elif p["age"] >= p["max_hold"]:
                exit_raw, reason = bar["c"], "TIME_EXIT"
            if exit_raw is not None:
                fill = exit_raw * (1 - slippage) * (1 - fee)
                pnl = p["qty"] * (fill - p["entry_fill"])
                cash += p["qty"] * fill
                trades.append({"symbol": symbol, "entry_time": p["entry_time"],
                               "exit_time": timestamp, "pnl": pnl, "reason": reason})
                del positions[symbol]

        # Update marks and drawdown after exits.
        equity = cash
        for symbol, p in positions.items():
            bar = bars.get(symbol)
            price = bar["c"] if bar else p["last_close"]
            p["last_close"] = price
            equity += p["qty"] * price * (1 - fee - slippage)
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak * 100)

        # Entries are processed in deterministic symbol order; one shared cash pool.
        for symbol, idx, signal in todays:
            if not signal or symbol in positions or len(positions) >= MAX_OPEN_POSITIONS:
                continue
            bar = bars[symbol]
            raw = bar["o"]
            if raw <= 0 or cash <= 0:
                continue
            stop_pct = cfg.get("stop_loss", v24.STOP_LOSS)
            target_pct = cfg.get("take_profit", v24.TAKE_PROFIT)
            stop = raw * (1 - stop_pct)
            target = raw * (1 + target_pct) if target_pct is not None else None
            entry_fill = raw * (1 + slippage) * (1 + fee)
            exit_stop_fill = stop * (1 - slippage) * (1 - fee)
            per_unit_risk = max(entry_fill - exit_stop_fill, entry_fill * 0.0001)
            equity_now = cash + sum(p["qty"] * p["last_close"] * (1 - fee - slippage)
                                    for p in positions.values())
            risk_budget = equity_now * RISK_FRACTION
            qty_risk = risk_budget / per_unit_risk
            qty_cap = equity_now * MAX_POSITION_FRACTION / entry_fill
            qty_cash = cash / entry_fill
            qty = min(qty_risk, qty_cap, qty_cash)
            if qty <= 0:
                continue
            cash -= qty * entry_fill
            positions[symbol] = {"qty": qty, "entry_fill": entry_fill, "entry_time": timestamp,
                                 "stop": stop, "target": target,
                                 "max_hold": int(cfg.get("max_hold_bars", v24.MAX_HOLD_BARS)),
                                 "age": 0, "last_close": bar["c"]}

    # Liquidate remaining positions at their final observed close, including costs.
    for symbol, p in list(positions.items()):
        bar = prepared[symbol]["candles"][-1]
        fill = bar["c"] * (1 - slippage) * (1 - fee)
        pnl = p["qty"] * (fill - p["entry_fill"])
        cash += p["qty"] * fill
        trades.append({"symbol": symbol, "entry_time": p["entry_time"],
                       "exit_time": bar["t"], "pnl": pnl, "reason": "FINAL_LIQUIDATION"})

    wins = [x["pnl"] for x in trades if x["pnl"] > 0]
    losses = [-x["pnl"] for x in trades if x["pnl"] < 0]
    gross_profit, gross_loss = sum(wins), sum(losses)
    return {
        "markets": len(prepared), "trades": len(trades),
        "net_pnl": round(cash - START_CASH, 4),
        "return_pct": round((cash / START_CASH - 1) * 100, 4),
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss else (None if not gross_profit else 999.0),
        "win_rate_pct": round(len(wins) / len(trades) * 100, 3) if trades else 0.0,
        "max_drawdown_pct": round(max_dd, 4),
        "ending_equity": round(cash, 4),
    }


def main():
    raw_markets = v24.fetch_markets()
    selected = v24.select_markets(raw_markets)[:v24.MAX_MARKETS]
    valid, rejected = [], []
    for market in selected:
        symbol = market if isinstance(market, str) else (market.get("symbol") or market.get("s"))
        if not symbol:
            continue
        try:
            status, candles, detail = v24.fetch_ohlc(symbol)
            if status == "OK" and len(candles) >= v24.MIN_CANDLES:
                valid.append((symbol, candles))
            else:
                rejected.append({"symbol": symbol, "reason": status if status != "OK" else "insufficient_history",
                                 "candles": len(candles), "detail": detail})
        except Exception as exc:
            rejected.append({"symbol": symbol, "reason": type(exc).__name__})
    if len(valid) < MIN_MARKETS:
        raise SystemExit(f"Fail closed: only {len(valid)} valid markets; need {MIN_MARKETS}")

    results = []
    for cfg in v24.CANDIDATES:
        result = simulate_portfolio(valid, cfg)
        results.append({"candidate": cfg["name"], **result})
        print("V28 PORTFOLIO", cfg["name"], json.dumps(result, sort_keys=True))
    results.sort(key=lambda x: (x["profit_factor"] or 0, x["return_pct"]), reverse=True)
    report = {
        "version": 28, "generated_utc": datetime.now(timezone.utc).isoformat(),
        "status": "BLOCKED", "research_only": True,
        "portfolio_model": {
            "synchronized_timestamps": True, "shared_cash": True,
            "starting_cash": START_CASH, "fee_per_side": FEE,
            "slippage_per_side": SLIPPAGE, "risk_per_trade_pct": RISK_FRACTION * 100,
            "max_position_equity_pct": MAX_POSITION_FRACTION * 100,
            "max_open_positions": MAX_OPEN_POSITIONS,
            "simultaneous_entry_order": "alphabetical symbol; cash checked before every entry",
            "ambiguous_ohlc_fill": "stop before target; conservative",
            "scope": "Each candidate is independently tested as one synchronized portfolio over the same selected markets and chronological 30% OOS period."
        },
        "valid_markets": len(valid), "rejected_markets": rejected,
        "candidate_results": results,
        "qualification": {x["candidate"]: False for x in results},
        "execution": {"entries_enabled": False, "paper_orders": False,
                      "real_trading": False, "withdrawals": False, "risk_lock": True},
        "limitations": [
            "Current-market selection may contain survivorship bias; delisted assets are not included.",
            "OHLC stop/target ordering is ambiguous; conservative stop-first ordering is used.",
            "This is a research simulator, not a production execution or liquidity model.",
            "No candidate is qualified by V28; V24 qualification remains mandatory.",
            "Candidate-specific ATR exits, trailing exits and EMA exits are not modeled in V28; V28 uses fixed stop/target defaults or candidate stop/target percentages."
        ]
    }
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"version": 28, "status": "BLOCKED", "valid_markets": len(valid),
                      "candidates": len(results), "best_candidate": results[0] if results else None,
                      "execution": report["execution"]}, ensure_ascii=False, indent=2))
    print("V28 RESEARCH ONLY. ALL EXECUTION LOCKED.")


if __name__ == "__main__":
    main()
