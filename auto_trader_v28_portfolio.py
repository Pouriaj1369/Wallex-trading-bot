"""V28 synchronized shared-cash portfolio research. Research only; never places orders."""
import copy
import json
import math
import time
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
MIN_COMMON_COVERAGE = 0.90
WALK_FORWARD_TRAIN_FRACTIONS = (0.50, 0.60, 0.70)
COST_SCENARIOS = {
    "BASE": {"fee": 0.003, "slippage": 0.002},
    "MODERATE": {"fee": 0.005, "slippage": 0.003},
    "STRESS": {"fee": 0.0075, "slippage": 0.005},
}
QUALIFICATION = {
    "minimum_markets": MIN_MARKETS,
    "minimum_trades_per_fold_and_cost": 30,
    "minimum_profit_factor_per_fold_and_cost": 1.15,
    "minimum_profitable_markets_per_fold_and_cost": 8,
    "minimum_return_pct_per_fold_and_cost": 0.0,
    "maximum_drawdown_pct_per_fold_and_cost": 15.0,
    "required_folds": len(WALK_FORWARD_TRAIN_FRACTIONS),
    "required_cost_scenarios": list(COST_SCENARIOS),
}


def _timestamp_map(candles, symbol):
    """Validate monotonic, unique timestamps and return timestamp -> candle."""
    result = {}
    previous = None
    for bar in candles:
        ts = bar.get("t")
        if not isinstance(ts, (int, float)):
            raise ValueError(f"{symbol}: invalid candle timestamp")
        if previous is not None and ts <= previous:
            raise ValueError(f"{symbol}: timestamps must be strictly increasing")
        if ts in result:
            raise ValueError(f"{symbol}: duplicate timestamp {ts}")
        result[ts] = bar
        previous = ts
    return result


def synchronize_markets(market_candles, min_common_coverage=MIN_COMMON_COVERAGE):
    """Align every market on exact common candle timestamps; fail closed on weak overlap."""
    maps = {}
    for symbol, candles in market_candles:
        # Do not silently drop short markets before measuring overlap: doing so
        # can make a weak multi-market panel appear perfectly synchronized.
        maps[symbol] = _timestamp_map(candles, symbol)
    if not maps:
        raise ValueError("No markets have enough candles to synchronize")
    common = set.intersection(*(set(x) for x in maps.values()))
    timeline = sorted(common)
    max_length = max(len(x) for x in maps.values())
    coverage = len(timeline) / max_length if max_length else 0.0
    if len(timeline) < 200 or coverage < min_common_coverage:
        raise ValueError(
            f"Fail closed: common timestamp coverage {coverage:.1%} "
            f"({len(timeline)} bars); require >= {min_common_coverage:.0%} and 200 bars"
        )
    aligned = {
        symbol: [mapping[ts] for ts in timeline]
        for symbol, mapping in maps.items()
    }
    return timeline, aligned, coverage


def _entry_exit_parameters(candles, signal_index, cfg, atr_values, exit_ema):
    """Resolve the same candidate-specific exit schema used by V24."""
    entry_raw = candles[signal_index + 1]["o"]
    if entry_raw <= 0:
        return None
    max_gap = cfg.get("max_entry_gap_pct")
    if max_gap is not None:
        signal_close = candles[signal_index]["c"]
        if signal_close <= 0 or entry_raw > signal_close * (1 + max_gap):
            return None

    entry_atr = atr_values[signal_index] if atr_values is not None else None
    if atr_values is not None and (entry_atr is None or entry_atr <= 0):
        return None

    stop_pct = cfg.get("stop_loss", v24.STOP_LOSS)
    target_pct = cfg.get("take_profit", v24.TAKE_PROFIT)
    stop = (
        entry_raw - entry_atr * cfg["atr_stop_multiple"]
        if cfg.get("atr_stop_multiple") is not None
        else entry_raw * (1 - stop_pct)
    )
    target = (
        entry_raw + entry_atr * cfg["atr_target_multiple"]
        if cfg.get("atr_target_multiple") is not None
        else entry_raw * (1 + target_pct) if target_pct is not None else None
    )
    if stop <= 0 or stop >= entry_raw or (target is not None and target <= entry_raw):
        return None
    return {
        "entry_raw": entry_raw,
        "entry_atr": entry_atr,
        "stop": stop,
        "target": target,
        "max_hold": int(cfg.get("max_hold_bars", v24.MAX_HOLD_BARS)),
        "exit_ema": exit_ema,
    }


def simulate_portfolio(
    market_candles, cfg, fee=FEE, slippage=SLIPPAGE,
    min_common_coverage=MIN_COMMON_COVERAGE, train_fraction=0.70
):
    """Simulate one strategy on an exact-time multi-market panel with shared cash."""
    timeline, aligned, common_coverage = synchronize_markets(
        market_candles, min_common_coverage=min_common_coverage
    )
    if not aligned:
        raise ValueError("No synchronized markets")
    n = len(timeline)
    if not 0.0 < train_fraction < 1.0:
        raise ValueError("train_fraction must be strictly between 0 and 1")
    split = int(n * train_fraction)
    prepared = {}
    for symbol, candles in aligned.items():
        signals = v24.get_signal_series(candles, cfg)
        if len(signals) != n:
            raise ValueError(f"{symbol}: signal series length mismatch")
        atr_values = (
            v24.atr_series(candles, 14)
            if any(k in cfg for k in ("atr_stop_multiple", "atr_target_multiple", "atr_trailing_multiple"))
            else None
        )
        exit_period = cfg.get("exit_below_ema") or cfg.get("exit_above_ema")
        exit_ema = v24.ema_series([x["c"] for x in candles], exit_period) if exit_period else None
        prepared[symbol] = {
            "candles": candles, "signals": signals,
            "atr": atr_values, "exit_ema": exit_ema,
        }

    cash = START_CASH
    positions = {}
    trades = []
    peak_equity = START_CASH
    max_drawdown = 0.0
    max_open_seen = 0
    max_exposure_seen = 0.0
    accepted_entries = 0

    # Every event uses the same timestamp and same aligned index for every market.
    for signal_index in range(max(split, 60), n - 1):
        bar_index = signal_index + 1
        timestamp = timeline[bar_index]
        bars = {s: item["candles"][bar_index] for s, item in prepared.items()}

        # Exit existing positions first. Stop has priority over target on ambiguous OHLC bars.
        exit_adverse_adjustment = 0.0
        for symbol in sorted(list(positions)):
            p = positions[symbol]
            bar = bars[symbol]
            p["age"] += 1
            active_stop = p["stop"]
            trailing_active = False
            if (
                p["trailing_activation"] is not None
                and p["trailing_distance"] is not None
                and p["highest_high"] >= p["entry_raw"] * (1 + p["trailing_activation"])
            ):
                trailing_active = True
                active_stop = max(active_stop, p["highest_high"] * (1 - p["trailing_distance"]))
            if p["atr_trailing_multiple"] is not None and p["entry_atr"] is not None:
                trailing_active = True
                active_stop = max(
                    active_stop,
                    p["highest_high"] - p["entry_atr"] * p["atr_trailing_multiple"],
                )

            break_even_level = p["entry_fill"] / ((1 - slippage) * (1 - fee))
            break_even_r = p["break_even_r"]
            initial_risk = max(p["entry_raw"] - p["stop"], p["entry_raw"] * 0.0001)
            break_even_active = (
                break_even_r is not None
                and p["highest_high"] >= p["entry_raw"] + initial_risk * break_even_r
            )
            if break_even_active:
                active_stop = max(active_stop, break_even_level)

            exit_raw, reason = None, None
            if bar["o"] <= active_stop:
                exit_raw = bar["o"]
                reason = "TRAIL_STOP" if trailing_active else "BREAKEVEN_STOP" if break_even_active else "STOP"
            elif bar["l"] <= active_stop:
                exit_raw = active_stop
                reason = "TRAIL_STOP" if trailing_active else "BREAKEVEN_STOP" if break_even_active else "STOP"
            elif p["target"] is not None and bar["h"] >= p["target"]:
                exit_raw, reason = p["target"], "TARGET"
            elif p["exit_ema"] is not None:
                ema_value = p["exit_ema"][bar_index]
                if ema_value is not None and p["exit_below_ema"] and bar["c"] < ema_value:
                    exit_raw, reason = bar["c"], "TREND_EXIT"
                elif ema_value is not None and p["exit_above_ema"] and bar["c"] > ema_value:
                    exit_raw, reason = bar["c"], "MEAN_REVERSION_EXIT"
            if exit_raw is None and p["age"] >= p["max_hold"]:
                exit_raw, reason = bar["c"], "TIME_EXIT"

            if exit_raw is not None:
                exit_fill = exit_raw * (1 - slippage) * (1 - fee)
                pnl = p["qty"] * (exit_fill - p["entry_fill"])
                cash += p["qty"] * exit_fill
                if reason not in ("STOP", "TRAIL_STOP", "BREAKEVEN_STOP"):
                    low_fill = bar["l"] * (1 - slippage) * (1 - fee)
                    exit_adverse_adjustment += p["qty"] * (low_fill - exit_fill)
                trades.append({
                    "symbol": symbol, "entry_time": p["entry_time"],
                    "exit_time": timestamp, "pnl": pnl, "reason": reason,
                })
                del positions[symbol]
            else:
                # The current bar's high may only arm a trail on the next completed bar.
                p["highest_high"] = max(p["highest_high"], bar["h"])

        # Mark all open positions at liquidation value. Drawdown uses the adverse intrabar low.
        close_equity = cash
        low_equity = cash + exit_adverse_adjustment
        for symbol, p in positions.items():
            bar = bars[symbol]
            close_equity += p["qty"] * bar["c"] * (1 - slippage) * (1 - fee)
            low_equity += p["qty"] * bar["l"] * (1 - slippage) * (1 - fee)
        peak_equity = max(peak_equity, close_equity)
        if peak_equity > 0:
            max_drawdown = max(max_drawdown, (peak_equity - low_equity) / peak_equity * 100)

        # Deterministic simultaneous entries, with one cash pool and all risk/exposure caps.
        for symbol in sorted(prepared):
            item = prepared[symbol]
            if not item["signals"][signal_index]:
                continue
            if symbol in positions or len(positions) >= MAX_OPEN_POSITIONS or cash <= 0:
                continue
            params = _entry_exit_parameters(
                item["candles"], signal_index, cfg, item["atr"], item["exit_ema"]
            )
            if params is None:
                continue
            raw = params["entry_raw"]
            entry_fill = raw * (1 + slippage) * (1 + fee)
            stop_fill = params["stop"] * (1 - slippage) * (1 - fee)
            per_unit_risk = max(entry_fill - stop_fill, entry_fill * 0.0001)
            equity_now = cash + sum(
                p["qty"] * bars[s]["c"] * (1 - slippage) * (1 - fee)
                for s, p in positions.items()
            )
            risk_budget = equity_now * RISK_FRACTION
            qty_risk = risk_budget / per_unit_risk
            qty_cap = equity_now * MAX_POSITION_FRACTION / entry_fill
            qty_cash = cash / entry_fill
            qty = min(qty_risk, qty_cap, qty_cash)
            if not math.isfinite(qty) or qty <= 0:
                continue
            cash -= qty * entry_fill
            positions[symbol] = {
                "qty": qty, "entry_fill": entry_fill, "entry_raw": raw,
                "entry_time": timestamp, "entry_atr": params["entry_atr"],
                "stop": params["stop"], "target": params["target"],
                "max_hold": params["max_hold"], "age": 0,
                "highest_high": raw,
                "trailing_activation": cfg.get("trailing_activation"),
                "trailing_distance": cfg.get("trailing_distance"),
                "atr_trailing_multiple": cfg.get("atr_trailing_multiple"),
                "break_even_r": cfg.get("break_even_r"),
                "exit_ema": item["exit_ema"],
                "exit_below_ema": cfg.get("exit_below_ema"),
                "exit_above_ema": cfg.get("exit_above_ema"),
            }
            accepted_entries += 1
            max_open_seen = max(max_open_seen, len(positions))

            # The entry occurs at this bar's open. Its remaining OHLC range must
            # be eligible to hit the initial stop/target on the same candle.
            # Resolve ambiguous bars stop-first, matching the portfolio's
            # conservative fill convention; never defer an entry-bar stop.
            entry_bar = bars[symbol]
            entry_stop = params["stop"]
            entry_target = params["target"]
            entry_exit_raw, entry_exit_reason = None, None
            if entry_bar["o"] <= entry_stop:
                entry_exit_raw, entry_exit_reason = entry_bar["o"], "STOP"
            elif entry_bar["l"] <= entry_stop:
                entry_exit_raw, entry_exit_reason = entry_stop, "STOP"
            elif entry_target is not None and entry_bar["h"] >= entry_target:
                entry_exit_raw, entry_exit_reason = entry_target, "TARGET"

            if entry_exit_raw is not None:
                entry_exit_fill = entry_exit_raw * (1 - slippage) * (1 - fee)
                entry_pnl = qty * (entry_exit_fill - entry_fill)
                cash += qty * entry_exit_fill
                low_fill = entry_bar["l"] * (1 - slippage) * (1 - fee)
                exit_adverse_adjustment += qty * (low_fill - entry_exit_fill)
                trades.append({
                    "symbol": symbol, "entry_time": timestamp,
                    "exit_time": timestamp, "pnl": entry_pnl,
                    "reason": entry_exit_reason,
                })
                del positions[symbol]

        # Re-mark after entries so the entry candle contributes to adverse drawdown.
        close_equity = cash
        low_equity = cash + exit_adverse_adjustment
        for symbol, p in positions.items():
            bar = bars[symbol]
            close_equity += p["qty"] * bar["c"] * (1 - slippage) * (1 - fee)
            low_equity += p["qty"] * bar["l"] * (1 - slippage) * (1 - fee)
        peak_equity = max(peak_equity, close_equity)
        if peak_equity > 0:
            max_drawdown = max(max_drawdown, (peak_equity - low_equity) / peak_equity * 100)

        exposure = sum(
            p["qty"] * bars[s]["c"] for s, p in positions.items()
        )
        if close_equity > 0:
            max_exposure_seen = max(max_exposure_seen, exposure / close_equity * 100)

    # Liquidate at the final common timestamp, never at per-market unsynchronized closes.
    final_time = timeline[-1]
    for symbol in sorted(list(positions)):
        p = positions.pop(symbol)
        final_bar = prepared[symbol]["candles"][-1]
        exit_fill = final_bar["c"] * (1 - slippage) * (1 - fee)
        pnl = p["qty"] * (exit_fill - p["entry_fill"])
        cash += p["qty"] * exit_fill
        trades.append({
            "symbol": symbol, "entry_time": p["entry_time"],
            "exit_time": final_time, "pnl": pnl, "reason": "FINAL_LIQUIDATION",
        })

    wins = [x["pnl"] for x in trades if x["pnl"] > 0]
    losses = [-x["pnl"] for x in trades if x["pnl"] < 0]
    pnl_by_market = {}
    for trade in trades:
        pnl_by_market[trade["symbol"]] = pnl_by_market.get(trade["symbol"], 0.0) + trade["pnl"]
    gross_profit, gross_loss = sum(wins), sum(losses)
    exit_reason_stats = {}
    for trade in trades:
        item = exit_reason_stats.setdefault(trade["reason"], {"trades": 0, "net_pnl": 0.0, "wins": 0})
        item["trades"] += 1
        item["net_pnl"] += trade["pnl"]
        item["wins"] += int(trade["pnl"] > 0)
    for reason, item in exit_reason_stats.items():
        reason_trades = [trade["pnl"] for trade in trades if trade["reason"] == reason]
        reason_wins = [pnl for pnl in reason_trades if pnl > 0]
        reason_losses = [-pnl for pnl in reason_trades if pnl < 0]
        item["net_pnl"] = round(item["net_pnl"], 4)
        item["win_rate_pct"] = round(item["wins"] / item["trades"] * 100, 2) if item["trades"] else 0.0
        item["average_pnl"] = round(sum(reason_trades) / len(reason_trades), 4) if reason_trades else 0.0
        item["average_win"] = round(sum(reason_wins) / len(reason_wins), 4) if reason_wins else 0.0
        item["average_loss"] = round(-sum(reason_losses) / len(reason_losses), 4) if reason_losses else 0.0
        del item["wins"]
    market_stats = {}
    for symbol in sorted(pnl_by_market):
        symbol_trades = [trade["pnl"] for trade in trades if trade["symbol"] == symbol]
        symbol_wins = [pnl for pnl in symbol_trades if pnl > 0]
        market_stats[symbol] = {
            "trades": len(symbol_trades),
            "net_pnl": round(pnl_by_market[symbol], 4),
            "win_rate_pct": round(len(symbol_wins) / len(symbol_trades) * 100, 2) if symbol_trades else 0.0,
            "average_pnl": round(sum(symbol_trades) / len(symbol_trades), 4) if symbol_trades else 0.0,
        }
    market_pnl = sorted(
        ({"symbol": symbol, **stats} for symbol, stats in market_stats.items()),
        key=lambda item: item["net_pnl"],
    )
    total_negative_market_pnl = sum(-x["net_pnl"] for x in market_pnl if x["net_pnl"] < 0)
    worst_five_loss = sum(-x["net_pnl"] for x in market_pnl[:5] if x["net_pnl"] < 0)
    return {
        "markets": len(prepared), "synchronized_bars": n,
        "common_timestamp_coverage_pct": round(common_coverage * 100, 3),
        "trades": len(trades), "accepted_entries": accepted_entries,
        "profitable_markets": sum(1 for value in pnl_by_market.values() if value > 0),
        "net_pnl": round(cash - START_CASH, 4),
        "return_pct": round((cash / START_CASH - 1) * 100, 4),
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss else (None if not gross_profit else 999.0),
        "win_rate_pct": round(len(wins) / len(trades) * 100, 3) if trades else 0.0,
        "max_drawdown_pct": round(max_drawdown, 4),
        "max_open_positions_seen": max_open_seen,
        "max_exposure_pct": round(max_exposure_seen, 4),
        "ending_equity": round(cash, 4),
        "exit_reason_breakdown": exit_reason_stats,
        "worst_market_pnl": market_pnl[:5],
        "best_market_pnl": market_pnl[-5:][::-1],
        "market_pnl_all": market_pnl,
        "worst_five_loss_concentration_pct": round(worst_five_loss / total_negative_market_pnl * 100, 2) if total_negative_market_pnl else 0.0,
    }


def _candidate_ranking_key(candidate):
    """Rank observed candidates by robust outcome before sample size; never qualify by rank."""
    return (
        candidate["qualified"],
        candidate["has_trades_in_every_fold_and_cost"],
        candidate["worst_return_all_folds_and_costs_pct"],
        candidate["worst_profit_factor_all_folds_and_costs"],
        candidate["worst_stress_return_pct"],
        candidate["minimum_trades_per_fold_and_cost"],
    )


def _passes_qualification(fold_results, valid_market_count):
    """Fail-closed gate: every fold must pass under every modeled cost regime."""
    if valid_market_count < QUALIFICATION["minimum_markets"]:
        return False
    if len(fold_results) != QUALIFICATION["required_folds"]:
        return False
    for fold in fold_results:
        for scenario in COST_SCENARIOS:
            metrics = fold["cost_scenarios"].get(scenario)
            if not metrics:
                return False
            pf = metrics["profit_factor"]
            if (
                metrics["trades"] < QUALIFICATION["minimum_trades_per_fold_and_cost"]
                or pf is None
                or pf < QUALIFICATION["minimum_profit_factor_per_fold_and_cost"]
                or metrics["profitable_markets"] < QUALIFICATION["minimum_profitable_markets_per_fold_and_cost"]
                or metrics["return_pct"] <= QUALIFICATION["minimum_return_pct_per_fold_and_cost"]
                or metrics["max_drawdown_pct"] > QUALIFICATION["maximum_drawdown_pct_per_fold_and_cost"]
            ):
                return False
    return True


def _build_research_candidates():
    """Return original candidates plus pre-registered entry/exit sensitivity variants.

    Variants are evaluated independently in every chronological fold and cost
    scenario. They do not alter the V24 source candidates or qualification gate.
    """
    candidates = [copy.deepcopy(cfg) for cfg in v24.CANDIDATES]
    base = next((cfg for cfg in candidates if cfg["name"] == "DONCHIAN_DI_ATR_CAP_CLOSE65"), None)
    if base is None:
        raise ValueError("Required anchor candidate DONCHIAN_DI_ATR_CAP_CLOSE65 is missing")

    variants = []
    for name, changes in [
        ("TP060", {"take_profit": 0.06}),
        ("TP100", {"take_profit": 0.10}),
        ("STOP035_TP080", {"stop_loss": 0.035, "take_profit": 0.08}),
        ("ADX30", {"adx_min": 30}),
        ("ATR_CAP20", {"max_atr_pct": 2.0}),
        ("ADX30_ATR_CAP20", {"adx_min": 30, "max_atr_pct": 2.0}),
    ]:
        cfg = copy.deepcopy(base)
        cfg["name"] = f"DONCHIAN_DI_ATR_CAP_CLOSE65_{name}"
        cfg.update(changes)
        variants.append(cfg)

    for name, stop_multiple, target_multiple in [
        ("ATR18_TARGET45", 1.8, 4.5),
        ("ATR22_TARGET66", 2.2, 6.6),
    ]:
        cfg = copy.deepcopy(base)
        cfg["name"] = f"DONCHIAN_DI_ATR_CAP_CLOSE65_{name}"
        cfg.pop("stop_loss", None)
        cfg.pop("take_profit", None)
        cfg["atr_stop_multiple"] = stop_multiple
        cfg["atr_target_multiple"] = target_multiple
        variants.append(cfg)

    names = [cfg["name"] for cfg in candidates + variants]
    if len(names) != len(set(names)):
        raise ValueError("Duplicate candidate name in research candidate set")
    return candidates + variants


def main():
    raw_markets = v24.fetch_markets()
    selected = v24.select_markets(raw_markets)[:v24.MAX_MARKETS]
    valid, rejected = [], []
    for index, market in enumerate(selected):
        symbol = market if isinstance(market, str) else (market.get("symbol") or market.get("s"))
        if not symbol:
            continue
        try:
            status, candles, detail = v24.fetch_ohlc(symbol)
            if status != "OK" or len(candles) < v24.MIN_CANDLES:
                rejected.append({
                    "symbol": symbol,
                    "reason": status if status != "OK" else "insufficient_history",
                    "candles": len(candles), "detail": detail,
                })
                continue
            span_seconds = candles[-1]["t"] - candles[0]["t"]
            coverage_days = span_seconds / 86400
            expected_bars = max(1, int(span_seconds // v24.BAR_SECONDS) + 1)
            density = len(candles) / expected_bars
            max_gap_hours = max(
                ((candles[i]["t"] - candles[i - 1]["t"]) / 3600 for i in range(1, len(candles))),
                default=0.0,
            )
            failures = []
            if coverage_days < v24.MIN_COVERAGE_DAYS:
                failures.append("coverage")
            if density < v24.MIN_CANDLE_DENSITY:
                failures.append("density")
            if max_gap_hours > v24.MAX_GAP_HOURS:
                failures.append("gap")
            if failures:
                rejected.append({
                    "symbol": symbol, "reason": ",".join(failures),
                    "coverage_days": round(coverage_days, 2),
                    "density_pct": round(density * 100, 2),
                    "max_gap_hours": round(max_gap_hours, 2),
                })
            else:
                valid.append((symbol, candles))
        except Exception as exc:
            rejected.append({"symbol": symbol, "reason": type(exc).__name__})
        if index < len(selected) - 1:
            time.sleep(v24.PAUSE)

    if len(valid) < MIN_MARKETS:
        raise SystemExit(f"Fail closed: only {len(valid)} quality markets; need {MIN_MARKETS}")

    # Validate the common panel once before evaluating any strategy.
    timeline, aligned, coverage = synchronize_markets(valid)
    synchronized = [(symbol, candles) for symbol, candles in aligned.items()]
    results = []
    research_candidates = _build_research_candidates()
    for cfg in research_candidates:
        fold_results = []
        for train_fraction in WALK_FORWARD_TRAIN_FRACTIONS:
            fold = {
                "train_fraction": train_fraction,
                "cost_scenarios": {},
            }
            for scenario_name, costs in COST_SCENARIOS.items():
                metrics = simulate_portfolio(
                    synchronized, cfg,
                    fee=costs["fee"], slippage=costs["slippage"],
                    train_fraction=train_fraction,
                )
                fold["cost_scenarios"][scenario_name] = metrics
            fold_results.append(fold)

        qualified = _passes_qualification(fold_results, len(valid))
        # Ranking is diagnostic only: prioritize worst-case stress-fold return,
        # then worst-case stress PF. Ranking never relaxes the qualification gate.
        stress_returns = [
            f["cost_scenarios"]["STRESS"]["return_pct"] for f in fold_results
        ]
        stress_pfs = [
            f["cost_scenarios"]["STRESS"]["profit_factor"] or 0.0
            for f in fold_results
        ]
        all_cell_metrics = [
            f["cost_scenarios"][scenario]
            for f in fold_results
            for scenario in COST_SCENARIOS
        ]
        cell_trade_counts = [m["trades"] for m in all_cell_metrics]
        all_returns = [m["return_pct"] for m in all_cell_metrics]
        all_profit_factors = [m["profit_factor"] or 0.0 for m in all_cell_metrics]
        candidate_result = {
            "candidate": cfg["name"],
            "qualified": qualified,
            "folds": fold_results,
            "minimum_trades_per_fold_and_cost": min(cell_trade_counts, default=0),
            "total_trades_all_folds_and_costs": sum(cell_trade_counts),
            "has_trades_in_every_fold_and_cost": bool(cell_trade_counts) and all(n > 0 for n in cell_trade_counts),
            "worst_stress_return_pct": round(min(stress_returns), 4),
            "worst_stress_profit_factor": round(min(stress_pfs), 4),
            "worst_return_all_folds_and_costs_pct": round(min(all_returns), 4),
            "worst_profit_factor_all_folds_and_costs": round(min(all_profit_factors), 4),
        }
        results.append(candidate_result)
        print(
            "V31 WALK_FORWARD_COST_GATE",
            cfg["name"],
            json.dumps(candidate_result, sort_keys=True),
            flush=True,
        )

    # Zero-trade candidates cannot outrank observed candidates. Among candidates
    # with complete observations, rank by worst return and PF across ALL nine
    # fold/cost cells before sample size; trade count is not a proxy for quality.
    results.sort(key=_candidate_ranking_key, reverse=True)
    qualified_count = sum(1 for x in results if x["qualified"])
    status = "QUALIFIED" if qualified_count else "BLOCKED"
    report = {
        "version": 31, "generated_utc": datetime.now(timezone.utc).isoformat(),
        "status": status, "research_only": True,
        "portfolio_model": {
            "synchronized_timestamps": True,
            "synchronization": "exact timestamp intersection; all assets share each simulated bar",
            "common_timestamp_coverage_pct": round(coverage * 100, 3),
            "synchronized_bars": len(timeline), "shared_cash": True,
            "starting_cash": START_CASH,
            "risk_per_trade_pct": RISK_FRACTION * 100,
            "max_position_equity_pct": MAX_POSITION_FRACTION * 100,
            "max_open_positions": MAX_OPEN_POSITIONS,
            "simultaneous_entry_order": "alphabetical symbol; cash and risk checked before every entry",
            "ambiguous_ohlc_fill": "stop before target; conservative",
            "candidate_exit_semantics": "V24 ATR stop/target, ATR trailing, percentage trailing, cost-aware break-even, EMA exits, max hold, and entry-gap filter are modeled.",
            "scope": "Three expanding chronological walk-forward OOS folds (50/50, 60/40, 70/30), each independently run under BASE, MODERATE, and STRESS fee/slippage assumptions with shared cash.",
        },
        "valid_markets": len(valid), "rejected_markets": rejected,
        "walk_forward_train_fractions": list(WALK_FORWARD_TRAIN_FRACTIONS),
        "cost_scenarios": COST_SCENARIOS,
        "qualification_criteria": QUALIFICATION,
        "qualified_candidates": qualified_count,
        "candidate_results": results,
        "sensitivity_experiment": {
            "anchor_candidate": "DONCHIAN_DI_ATR_CAP_CLOSE65",
            "variant_count": len(research_candidates) - len(v24.CANDIDATES),
            "variant_dimensions": ["fixed take-profit 6% and 10%", "fixed stop 3.5% with 8% target", "ADX minimum 30", "ATR cap 2.0%", "combined ADX/ATR filters", "ATR stop/target 1.8/4.5 and 2.2/6.6"],
            "selection_policy": "All variants are pre-registered and evaluated across every fold and cost scenario; no variant is selected from OOS results for live use.",
        },
        "execution": {
            "entries_enabled": False, "paper_orders": False,
            "real_trading": False, "withdrawals": False, "risk_lock": True,
        },
        "limitations": [
            "Current-market selection may contain survivorship bias; delisted assets are not included.",
            "OHLC stop/target ordering is ambiguous; stop-first ordering is conservative.",
            "The model does not reproduce exchange queue position, order-book liquidity, or partial fills.",
            "A candidate must pass every fold and every cost scenario; ranking is diagnostic and cannot override the gate.",
            "This is research qualification only; it does not authorize or enable paper or real execution.",
            "Exact timestamp intersection can reduce the market universe; rejected markets and overlap coverage are reported.",
        ],
    }
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "version": 30, "status": status, "valid_markets": len(valid),
        "synchronized_bars": len(timeline), "common_coverage_pct": round(coverage * 100, 3),
        "candidates": len(results), "original_candidates": len(v24.CANDIDATES), "pre_registered_sensitivity_variants": len(research_candidates) - len(v24.CANDIDATES), "qualified_candidates": qualified_count,
        "best_candidate": results[0] if results else None,
        "execution": report["execution"],
    }, ensure_ascii=False, indent=2), flush=True)
    print("V30 RESEARCH ONLY. ALL EXECUTION LOCKED.", flush=True)


if __name__ == "__main__":
    main()
