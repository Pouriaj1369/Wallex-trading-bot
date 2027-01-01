"""V28 synchronized shared-cash portfolio research. Research only; never places orders."""
import json
from datetime import datetime, timezone
from pathlib import Path
import auto_trader_v29 as v29

CACHE = Path("auto_trader_v29_candles.json")
OUTPUT = Path("auto_trader_v29_portfolio_report.json")
START_EQUITY = 100_000.0
MAX_OPEN_POSITIONS = 4
MAX_POSITION_EQUITY_FRACTION = 0.25
MAX_TOTAL_EXPOSURE_FRACTION = 0.80
RISK_PER_TRADE_FRACTION = 0.005
TRAIN_FRACTION = 0.70
COSTS = [
    {"name": "BASE", "fee": 0.003, "slippage": 0.002},
    {"name": "MODERATE", "fee": 0.005, "slippage": 0.003},
    {"name": "STRESS", "fee": 0.0075, "slippage": 0.005},
]


def allocate_entry_notionals(desired, available_cash, remaining_exposure, slots):
    """Pro-rata allocation prevents simultaneous symbols from spending the same cash."""
    if slots <= 0 or not desired or available_cash <= 0 or remaining_exposure <= 0:
        return {}
    ranked = sorted(desired)
    chosen = ranked[:slots]
    capacity = min(float(available_cash), float(remaining_exposure))
    total = sum(max(0.0, float(desired[s])) for s in chosen)
    if total <= 0:
        return {}
    scale = min(1.0, capacity / total)
    return {s: max(0.0, float(desired[s])) * scale for s in chosen}


def _equity(cash, positions, fee, slippage):
    liquidation_factor = (1 - fee) * (1 - slippage)
    return cash + sum(p["qty"] * p["last_close"] * liquidation_factor for p in positions.values())


def _close_position(symbol, pos, raw_price, reason, timestamp, cash, fee, slippage, trades):
    exit_fill = raw_price * (1 - slippage) * (1 - fee)
    pnl = pos["qty"] * (exit_fill - pos["entry_fill"])
    cash += pos["qty"] * exit_fill
    trades.append({
        "symbol": symbol, "entry_time": pos["entry_time"], "exit_time": timestamp,
        "pnl": pnl, "reason": reason, "entry_notional": pos["qty"] * pos["entry_fill"]
    })
    return cash


def run_shared_cash_portfolio(candles_by_symbol, cfg, fee, slippage, train_fraction=TRAIN_FRACTION):
    """One synchronized portfolio across all markets, one cash pool, conservative stop-first fills."""
    markets = {}
    timeline = set()
    for symbol, candles in candles_by_symbol.items():
        split = int(len(candles) * train_fraction)
        if split < 61 or len(candles) <= split + 1:
            continue
        signals = v29.get_signal_series(candles, cfg)
        atrs = v29.atr_series(candles, 14) if any(
            k in cfg for k in ("atr_stop_multiple", "atr_target_multiple", "atr_trailing_multiple")
        ) else None
        exit_period = cfg.get("exit_below_ema") or cfg.get("exit_above_ema")
        exit_ema = v29.ema_series([x["c"] for x in candles], exit_period) if exit_period else None
        index = {bar["t"]: i for i, bar in enumerate(candles)}
        markets[symbol] = {
            "candles": candles, "split": split, "signals": signals, "atrs": atrs,
            "exit_ema": exit_ema, "index": index
        }
        timeline.update(bar["t"] for bar in candles[split + 1:])

    if not markets or not timeline:
        return {"markets": len(markets), "trades": 0, "return_pct": 0.0, "profit_factor": None,
                "max_drawdown_pct": 0.0, "net_pnl": 0.0, "max_open_positions": 0,
                "peak_gross_exposure_pct": 0.0, "capacity_rejections": 0}

    cash = START_EQUITY
    positions = {}
    trades = []
    peak_equity = START_EQUITY
    max_dd = 0.0
    observed_max_positions = 0
    peak_gross_exposure = 0.0
    capacity_rejections = 0
    last_timestamp = max(timeline)

    for timestamp in sorted(timeline):
        bars_now = {}
        closed_this_bar = set()

        # Exit existing positions first. Stop is checked before target when OHLC ordering is unknown.
        for symbol in list(positions):
            market = markets[symbol]
            idx = market["index"].get(timestamp)
            if idx is None:
                continue
            bar = market["candles"][idx]
            pos = positions[symbol]
            pos["last_close"] = bar["c"]
            active_stop = pos["stop"]
            trail_active = False
            if pos["trailing_activation"] is not None and pos["highest_high"] >= pos["entry_raw"] * (1 + pos["trailing_activation"]):
                active_stop = max(active_stop, pos["highest_high"] * (1 - pos["trailing_distance"]))
                trail_active = True
            if pos["atr_trailing_multiple"] is not None:
                active_stop = max(active_stop, pos["highest_high"] - pos["entry_atr"] * pos["atr_trailing_multiple"])
                trail_active = True
            if pos["break_even_r"] is not None:
                initial_risk = max(pos["entry_raw"] - pos["stop"], pos["entry_raw"] * 0.0001)
                be_level = pos["entry_fill"] / ((1 - slippage) * (1 - fee))
                if pos["highest_high"] >= pos["entry_raw"] + initial_risk * pos["break_even_r"]:
                    active_stop = max(active_stop, be_level)
            reason = None
            raw_exit = None
            if bar["l"] <= active_stop:
                reason = "TRAIL_STOP" if trail_active else (
                    "BREAKEVEN_STOP" if pos["break_even_r"] is not None and active_stop >= pos["entry_fill"] / ((1 - slippage) * (1 - fee)) else "STOP"
                )
                raw_exit = min(active_stop, bar["o"])
            elif pos["target"] is not None and bar["h"] >= pos["target"]:
                reason, raw_exit = "TARGET", pos["target"]
            else:
                ema = market["exit_ema"][idx] if market["exit_ema"] is not None else None
                if cfg.get("exit_above_ema") and ema is not None and bar["c"] > ema:
                    reason, raw_exit = "MEAN_REVERSION_EXIT", bar["c"]
                elif cfg.get("exit_below_ema") and ema is not None and bar["c"] < ema:
                    reason, raw_exit = "TREND_EXIT", bar["c"]
                elif idx >= pos["last_bar_idx"]:
                    reason, raw_exit = "TIME_EXIT", bar["c"]
            if reason:
                cash = _close_position(symbol, pos, raw_exit, reason, timestamp, cash, fee, slippage, trades)
                del positions[symbol]
                closed_this_bar.add(symbol)
            else:
                pos["highest_high"] = max(pos["highest_high"], bar["h"])
                pos["last_close"] = bar["c"]
            bars_now[symbol] = (idx, bar)

        # Signals are from the prior completed 4h candle; entries fill at this candle's open.
        candidates = {}
        for symbol, market in markets.items():
            idx = market["index"].get(timestamp)
            if idx is None or idx <= market["split"] or symbol in positions or symbol in closed_this_bar:
                continue
            if market["signals"][idx - 1]:
                bar = market["candles"][idx]
                raw_entry = bar["o"]
                entry_fill = raw_entry * (1 + slippage) * (1 + fee)
                atr_values = market["atrs"]
                entry_atr = atr_values[idx - 1] if atr_values is not None else None
                if atr_values is not None and (entry_atr is None or entry_atr <= 0):
                    continue
                stop_pct = cfg.get("stop_loss", v29.STOP_LOSS)
                target_pct = cfg.get("take_profit", v29.TAKE_PROFIT)
                stop = raw_entry - entry_atr * cfg["atr_stop_multiple"] if cfg.get("atr_stop_multiple") is not None else raw_entry * (1 - stop_pct)
                target = raw_entry + entry_atr * cfg["atr_target_multiple"] if cfg.get("atr_target_multiple") is not None else (
                    raw_entry * (1 + target_pct) if target_pct is not None else None
                )
                risk_cash = max(0.0, _equity(cash, positions, fee, slippage)) * RISK_PER_TRADE_FRACTION
                per_unit_risk = max(entry_fill - stop * (1 - slippage) * (1 - fee), entry_fill * 0.0001)
                desired_qty = risk_cash / per_unit_risk
                desired_notional = min(desired_qty * entry_fill, _equity(cash, positions, fee, slippage) * MAX_POSITION_EQUITY_FRACTION)
                candidates[symbol] = {
                    "desired": desired_notional, "idx": idx, "bar": bar, "entry_raw": raw_entry,
                    "entry_fill": entry_fill, "entry_atr": entry_atr, "stop": stop, "target": target,
                    "last_bar_idx": min(len(market["candles"]) - 1, idx + cfg.get("max_hold_bars", v29.MAX_HOLD_BARS)),
                }

        if candidates:
            equity_now = _equity(cash, positions, fee, slippage)
            gross_exposure = sum(p["qty"] * p["last_close"] for p in positions.values())
            remaining_exposure = max(0.0, equity_now * MAX_TOTAL_EXPOSURE_FRACTION - gross_exposure)
            slots = max(0, MAX_OPEN_POSITIONS - len(positions))
            # Rotate simultaneous tie-break priority by bar to avoid permanent symbol-order bias.
            symbols = sorted(candidates)
            if symbols and slots < len(symbols):
                offset = (timestamp // v29.BAR_SECONDS) % len(symbols)
                symbols = (symbols[offset:] + symbols[:offset])[:slots]
            desired = {s: candidates[s]["desired"] for s in symbols}
            allocations = allocate_entry_notionals(desired, cash, remaining_exposure, slots)
            capacity_rejections += max(0, len(candidates) - len(allocations))
            for symbol, notional in allocations.items():
                if notional <= 0:
                    continue
                item = candidates[symbol]
                qty = min(notional / item["entry_fill"], cash / item["entry_fill"])
                if qty <= 0:
                    continue
                cash -= qty * item["entry_fill"]
                market = markets[symbol]
                positions[symbol] = {
                    "qty": qty, "entry_raw": item["entry_raw"], "entry_fill": item["entry_fill"],
                    "entry_time": timestamp, "stop": item["stop"], "target": item["target"],
                    "highest_high": item["entry_raw"], "entry_atr": item["entry_atr"],
                    "trailing_activation": cfg.get("trailing_activation"),
                    "trailing_distance": cfg.get("trailing_distance"),
                    "atr_trailing_multiple": cfg.get("atr_trailing_multiple"),
                    "break_even_r": cfg.get("break_even_r"),
                    "last_bar_idx": item["last_bar_idx"], "last_close": item["bar"]["c"],
                }
                # Conservatively process stop/target on the entry candle too (stop wins ties).
                bar = item["bar"]
                pos = positions[symbol]
                immediate_reason = None
                immediate_raw = None
                if bar["l"] <= pos["stop"]:
                    immediate_reason, immediate_raw = "STOP", min(pos["stop"], bar["o"])
                elif pos["target"] is not None and bar["h"] >= pos["target"]:
                    immediate_reason, immediate_raw = "TARGET", pos["target"]
                if immediate_reason:
                    cash = _close_position(symbol, pos, immediate_raw, immediate_reason, timestamp, cash, fee, slippage, trades)
                    del positions[symbol]
                else:
                    pos["highest_high"] = max(pos["highest_high"], bar["h"])
            observed_max_positions = max(observed_max_positions, len(positions))

        equity = _equity(cash, positions, fee, slippage)
        gross = sum(p["qty"] * p["last_close"] for p in positions.values())
        peak_gross_exposure = max(peak_gross_exposure, gross / equity * 100 if equity > 0 else 0.0)
        peak_equity = max(peak_equity, equity)
        max_dd = max(max_dd, (peak_equity - equity) / peak_equity * 100 if peak_equity > 0 else 0.0)

    # Liquidate all remaining positions at the final available close.
    for symbol, pos in list(positions.items()):
        market = markets[symbol]
        last_bar = market["candles"][-1]
        cash = _close_position(symbol, pos, last_bar["c"], "END_OF_TEST", last_bar["t"], cash, fee, slippage, trades)
        del positions[symbol]

    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] < 0]
    gross_profit = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    net_pnl = sum(t["pnl"] for t in trades)

    # Equal-weight passive benchmark over the same per-market OOS window.
    benchmark_returns = []
    for symbol, market in markets.items():
        first_oos = market["candles"][market["split"] + 1]
        final_bar = market["candles"][-1]
        entry_cost = first_oos["o"] * (1 + slippage) * (1 + fee)
        exit_value = final_bar["c"] * (1 - slippage) * (1 - fee)
        if entry_cost > 0:
            benchmark_returns.append(exit_value / entry_cost - 1)
    buy_hold_return_pct = (
        round(sum(benchmark_returns) / len(benchmark_returns) * 100, 3)
        if benchmark_returns else None
    )

    market_trade_summary = {}
    for symbol in sorted(markets):
        rows = [trade for trade in trades if trade["symbol"] == symbol]
        market_wins = sum(1 for trade in rows if trade["pnl"] > 0)
        market_trade_summary[symbol] = {
            "trades": len(rows),
            "wins": market_wins,
            "net_pnl": round(sum(trade["pnl"] for trade in rows), 2),
            "win_rate_pct": round(market_wins / len(rows) * 100, 2) if rows else 0.0,
            "average_trade_pnl": round(sum(trade["pnl"] for trade in rows) / len(rows), 2) if rows else 0.0,
        }
    return {
        "markets": len(markets), "trades": len(trades), "wins": len(wins),
        "win_rate_pct": round(len(wins) / len(trades) * 100, 2) if trades else 0.0,
        "profit_factor": round(gross_profit / gross_loss, 3) if gross_loss else (None if not trades else "infinite"),
        "gross_profit": round(gross_profit, 2), "gross_loss": round(gross_loss, 2),
        "net_pnl": round(net_pnl, 2), "return_pct": round((cash / START_EQUITY - 1) * 100, 3),
        "buy_hold_equal_weight_return_pct": buy_hold_return_pct,
        "excess_vs_buy_hold_pct": round((cash / START_EQUITY - 1) * 100 - buy_hold_return_pct, 3) if buy_hold_return_pct is not None else None,
        "market_trade_summary": market_trade_summary,
        "ending_equity": round(cash, 2), "max_drawdown_pct": round(max_dd, 3),
        "max_open_positions": observed_max_positions, "peak_gross_exposure_pct": round(peak_gross_exposure, 2),
        "capacity_rejections": capacity_rejections,
        "assumptions": {
            "initial_shared_cash": START_EQUITY, "max_open_positions": MAX_OPEN_POSITIONS,
            "max_position_equity_pct": MAX_POSITION_EQUITY_FRACTION * 100,
            "max_total_exposure_pct": MAX_TOTAL_EXPOSURE_FRACTION * 100,
            "risk_per_trade_pct": RISK_PER_TRADE_FRACTION * 100,
            "simultaneous_entries": "pro-rata cash/exposure allocation; rotating deterministic tie-break when signals exceed slots",
            "intrabar_ambiguity": "stop-first; conservative fill at stop or opening gap",
            "fees_and_slippage": "charged on both entry and exit",
        },
    }



def rank_candidate_results(results):
    """Rank only candidates with executed trades; return zero-trade diagnostics separately."""
    all_rows = [
        {"name": name, "base": costs["BASE"], "moderate": costs["MODERATE"], "stress": costs["STRESS"]}
        for name, costs in results.items()
    ]
    active = sorted(
        [x for x in all_rows if x["base"]["trades"] > 0],
        key=lambda x: (
            x["stress"]["return_pct"], x["moderate"]["return_pct"], x["base"]["return_pct"],
            x["stress"]["profit_factor"] if isinstance(x["stress"]["profit_factor"], (int, float)) else -1,
        ),
        reverse=True,
    )
    return active, [x["name"] for x in all_rows if x["base"]["trades"] == 0]



def _write_blocked_input_report(reason):
    """Record unavailable inputs as a fail-closed diagnostic, not a workflow crash."""
    report = {
        "version": 29,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "status": "BLOCKED_MISSING_INPUT",
        "research_only": True,
        "markets": 0,
        "candidate_count": 0,
        "results": {},
        "limitations": [reason, "No portfolio simulation was run because validated V29 candles were unavailable."],
        "execution": {
            "entries_enabled": False, "paper_orders": False,
            "real_trading": False, "withdrawals": False, "risk_lock": True
        },
        "note": "Missing research input is not treated as a strategy pass; V25 remains the controlling fail-closed qualification gate."
    }
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"version": 29, "status": report["status"], "reason": reason,
                      "execution": report["execution"]}, ensure_ascii=False, indent=2))


def main():
    if not CACHE.exists():
        _write_blocked_input_report("Missing V29 candle cache; V28 skipped safely. Run the dedicated V29 workflow to refresh candle data.")
        return
    cache = json.loads(CACHE.read_text(encoding="utf-8"))
    if cache.get("source_report_version") != 24 or not isinstance(cache.get("symbols"), dict):
        raise SystemExit("Invalid V29 candle cache; fail closed.")
    candles = cache["symbols"]
    if len(candles) < 20:
        raise SystemExit(f"Insufficient validated markets for shared portfolio test: {len(candles)}")
    results = {}
    for cfg in v29.CANDIDATES:
        results[cfg["name"]] = {}
        for scenario in COSTS:
            result = run_shared_cash_portfolio(candles, cfg, scenario["fee"], scenario["slippage"])
            results[cfg["name"]][scenario["name"]] = result
        print("V28 PORTFOLIO", cfg["name"], json.dumps(results[cfg["name"]], sort_keys=True), flush=True)

    ranked, zero_trade_candidates = rank_candidate_results(results)
    ranked_min_30_trades = [x for x in ranked if x["base"]["trades"] >= 30]
    # Zero-trade names are returned by the ranking helper and never promoted.
    report = {
        "version": 29, "generated_utc": datetime.now(timezone.utc).isoformat(),
        "status": "BLOCKED", "research_only": True, "markets": len(candles),
        "candidate_count": len(results), "nonzero_trade_candidate_count": len(ranked),
        "min_30_trade_candidate_count": len(ranked_min_30_trades), "train_fraction": TRAIN_FRACTION,
        "portfolio_model": {
            "initial_shared_cash": START_EQUITY, "max_open_positions": MAX_OPEN_POSITIONS,
            "max_position_equity_pct": MAX_POSITION_EQUITY_FRACTION * 100,
            "max_total_exposure_pct": MAX_TOTAL_EXPOSURE_FRACTION * 100,
            "risk_per_trade_pct": RISK_PER_TRADE_FRACTION * 100,
            "synchronized_timestamps": True, "one_shared_cash_pool": True,
        },
        "results": results, "ranked_for_research_only": ranked[:15],
        "ranked_min_30_trades_for_research_only": ranked_min_30_trades[:15],
        "zero_trade_candidate_count": len(zero_trade_candidates),
        "zero_trade_candidates": zero_trade_candidates,
        "limitations": [
            "This is a synchronized portfolio diagnostic, not a qualification gate.",
            "Candidate selection and thresholds have already been explored on related history; a new untouched holdout is required.",
            "Survivorship bias remains because the current market list excludes unavailable delisted instruments.",
            "Four-hour candle OHLC cannot reveal intrabar order; stop-first handling is conservative but not a true tick replay.",
            "No spread/order-book depth or exchange-specific minimum order constraints are modeled beyond fee and slippage assumptions.",
        ],
        "execution": {"entries_enabled": False, "paper_orders": False, "real_trading": False, "withdrawals": False, "risk_lock": True},
        "note": "No candidate can be approved by V28. V25 remains the controlling fail-closed qualification gate.",
    }
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"version": 29, "status": "BLOCKED", "markets": len(candles), "candidates": len(results),
                      "nonzero_trade_candidates": len(ranked), "zero_trade_candidates": len(zero_trade_candidates),
                      "top_research_only": [{"name": x["name"], "base_return_pct": x["base"]["return_pct"],
                                             "stress_return_pct": x["stress"]["return_pct"],
                                             "stress_pf": x["stress"]["profit_factor"]} for x in ranked[:5]],
                      "execution": report["execution"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
