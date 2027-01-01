"""V27: auditable regime and data-quality diagnostics; research only."""
import json
import math
from datetime import datetime, timezone
from pathlib import Path

SOURCE = Path("auto_trader_v29_report.json")
OUTPUT = Path("auto_trader_v29_regime_audit_report.json")
REGIMES = ("BULL", "BEAR", "SIDEWAYS")
MIN_REGIME_TRADES = 30
MIN_REGIME_WINDOWS = 8


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def main():
    if not SOURCE.exists():
        raise SystemExit(f"Missing V29 source report: {SOURCE}")
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 29:
        raise SystemExit("V27 requires V29 schema; fail closed")
    if any(data.get(k) is not False for k in ("entries_enabled", "paper_orders", "real_trading", "withdrawals")):
        raise SystemExit("V29 execution lock is not fully disabled; refusing analysis")

    params = data.get("candidate_parameters")
    summaries = data.get("base_cost_summaries")
    diagnostics = data.get("base_cost_trade_diagnostics")
    costs = data.get("cost_sensitivity")
    folds = data.get("walk_forward_fold_robustness", {}).get("candidates")
    if not all(isinstance(x, dict) for x in (summaries, diagnostics, costs, folds)):
        raise SystemExit("V29 report is missing required diagnostic sections")
    if not isinstance(params, list) or not params:
        raise SystemExit("V29 candidate parameters are missing")
    names = [p.get("name") for p in params if isinstance(p, dict)]
    if not names or len(names) != len(set(names)):
        raise SystemExit("V29 candidate names are missing or duplicated")

    results = []
    data_warnings = []
    for name in names:
        summary = summaries.get(name, {})
        diag = diagnostics.get(name, {})
        regimes = summary.get("regime_windows", {}) if isinstance(summary, dict) else {}
        entry_regimes = diag.get("entry_regime_diagnostics_lookback_30d", {}) if isinstance(diag, dict) else {}
        regime_rows = {}
        for regime in REGIMES:
            w = regimes.get(regime, {}) if isinstance(regimes, dict) else {}
            e = entry_regimes.get(regime, {}) if isinstance(entry_regimes, dict) else {}
            windows = number(w.get("windows")) or 0
            trades = number(w.get("total_trades")) or 0
            strat = number(w.get("average_strategy_return_pct"))
            bench = number(w.get("average_buy_hold_pct"))
            pf = number(e.get("profit_factor"))
            entry_trades = number(e.get("trades")) or 0
            regime_rows[regime] = {
                "oos_windows": int(windows),
                "oos_trades": int(trades),
                "average_strategy_return_pct": strat,
                "average_buy_hold_return_pct": bench,
                "average_excess_vs_buy_hold_pct": round(strat - bench, 4) if strat is not None and bench is not None else None,
                "entry_lookback_30d_trades": int(entry_trades),
                "entry_lookback_30d_profit_factor": pf,
                "entry_lookback_30d_net_pnl_tmn": number(e.get("net_pnl_tmn")),
                "evidence_sufficient": windows >= MIN_REGIME_WINDOWS and trades >= MIN_REGIME_TRADES and entry_trades >= MIN_REGIME_TRADES,
            }
        stress = costs.get("STRESS", {}).get(name, {}) if isinstance(costs.get("STRESS"), dict) else {}
        stress_pf = number(stress.get("pooled_profit_factor"))
        stress_return = number(stress.get("average_oos_market_return_pct"))
        fold = folds.get(name, {}) if isinstance(folds, dict) else {}
        fold_rows = fold.get("folds", []) if isinstance(fold, dict) else []
        fold_returns = [number(x.get("average_oos_market_return_pct")) for x in fold_rows if isinstance(x, dict)]
        fold_pfs = [number(x.get("pooled_profit_factor")) for x in fold_rows if isinstance(x, dict)]
        stable_folds = len(fold_rows) == 3 and all(x is not None and x > 0 for x in fold_returns) and all(x is not None and x > 1 for x in fold_pfs)
        supported_regimes = [
            regime for regime, row in regime_rows.items()
            if row["evidence_sufficient"]
            and row["average_strategy_return_pct"] is not None
            and row["average_strategy_return_pct"] > 0
            and row["entry_lookback_30d_profit_factor"] is not None
            and row["entry_lookback_30d_profit_factor"] > 1
        ]
        results.append({
            "name": name,
            "kind": next((p.get("kind", "unknown") for p in params if isinstance(p, dict) and p.get("name") == name), "unknown"),
            "regimes": regime_rows,
            "supported_regimes_for_further_validation_only": supported_regimes,
            "stress_profit_factor": stress_pf,
            "stress_return_pct": stress_return,
            "three_fold_positive_and_pf_gt_1": stable_folds,
            "upstream_qualification": data.get("qualification", {}).get(name) is True,
        })

    valid_markets = int(number(data.get("valid_markets")) or 0)
    selected_markets = int(number(data.get("markets_selected")) or 0)
    history_quality = data.get("history_quality") if isinstance(data.get("history_quality"), dict) else {}
    rejected_markets = data.get("rejected_markets") if isinstance(data.get("rejected_markets"), dict) else {}
    rejection_reason_counts = {}
    for symbol, reason in rejected_markets.items():
        reason_text = str(reason)
        if reason_text.startswith("API_FETCH_ERROR:"):
            category = "API_FETCH_ERROR"
        elif reason_text.startswith("INSUFFICIENT_HISTORY:"):
            category = "INSUFFICIENT_HISTORY"
        elif reason_text.startswith("QUALITY:"):
            category = "QUALITY"
        elif reason_text.startswith("OK;") and "candles=" in reason_text:
            # Backward-compatible classification for reports generated before V28.
            category = "INSUFFICIENT_CANDLES"
        elif "gap>" in reason_text:
            category = "GAP"
        elif "coverage<" in reason_text:
            category = "COVERAGE"
        else:
            category = reason_text.split(":", 1)[0].split(";", 1)[0].strip() or "UNSPECIFIED"
        rejection_reason_counts[category] = rejection_reason_counts.get(category, 0) + 1
        data_warnings.append(f"{symbol} excluded [{category}]: {reason_text}")
    if valid_markets < selected_markets:
        data_warnings.append(f"{selected_markets - valid_markets} selected markets were excluded from valid history.")
    if valid_markets < 20:
        data_warnings.append("Fewer than 20 valid markets; cross-market conclusions are weak.")
    for name, quality in history_quality.items():
        if not isinstance(quality, dict):
            data_warnings.append(f"{name}: malformed history-quality record.")
            continue
        density = number(quality.get("bar_density_pct"))
        max_gap = number(quality.get("max_gap_hours"))
        if density is not None and density < 95:
            data_warnings.append(f"{name}: bar density below 95% ({density:.2f}%).")
        if max_gap is not None and max_gap > 24:
            data_warnings.append(f"{name}: history gap exceeds 24 hours ({max_gap:.2f}h).")

    report = {
        "version": 29,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "source_report": str(SOURCE),
        "source_generated_utc": data.get("generated_utc"),
        "status": "BLOCKED",
        "research_only": True,
        "candidate_count": len(results),
        "valid_markets": valid_markets,
        "data_quality": {
            "selected_markets": selected_markets,
            "valid_markets": valid_markets,
            "excluded_markets": len(rejected_markets),
            "rejection_reason_counts": rejection_reason_counts,
            "history_status_counts": data.get("history_status_counts", {}),
            "history_quality_thresholds": data.get("history_quality_thresholds", {}),
            "excluded_market_details": rejected_markets,
            "per_market_history_quality": history_quality,
        },
        "data_quality_warnings": sorted(set(data_warnings)),
        "methodology": {
            "oos_regime_windows": "V29 labels completed OOS windows by their realized price move; descriptive only, not a tradable signal.",
            "entry_regime": "V29 labels entries using the preceding 30-day price move, available before entry.",
            "minimum_evidence": {"oos_windows_per_regime": MIN_REGIME_WINDOWS, "oos_trades_per_regime": MIN_REGIME_TRADES, "entry_regime_trades": MIN_REGIME_TRADES},
            "limitations": [
                "Regime-window averages are not pooled portfolio returns.",
                "Entry-regime profit factor is descriptive and is not independently walk-forward validated.",
                "V29 simulations are independent per market, not a synchronized shared-cash portfolio.",
                "The three walk-forward cut points have overlapping OOS intervals and are not independent samples.",
                "Current market selection may contain survivorship bias; delisted-market history is not available in this report."
            ]
        },
        "candidates": results,
        "research_priorities": [
            "Do not trade any candidate: V29 qualification remains the controlling gate.",
            "Investigate only regime/candidate combinations with sufficient window and trade counts; require a new untouched holdout.",
            "Build a synchronized portfolio simulator with shared cash, simultaneous signals, exposure caps, realistic spread/fees, and conservative fill ordering.",
            "Add historical inactive/delisted markets where reliable data exists.",
            "Keep the original V29 thresholds unchanged; do not optimize on the final holdout.",
            "Retry transient hourly-history requests with overlapping time windows; keep incomplete 4h buckets excluded rather than synthesizing candles.",
            "Use the per-market exclusion details to distinguish API fetch failures from genuine sparse or incomplete market history."
        ],
        "execution": {
            "entries_enabled": False,
            "paper_orders": False,
            "real_trading": False,
            "withdrawals": False,
            "risk_lock": True
        }
    }
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "version": 29,
        "status": report["status"],
        "candidates": len(results),
        "valid_markets": valid_markets,
        "supported_regime_pairs_for_research_only": sum(bool(r["supported_regimes_for_further_validation_only"]) for r in results),
        "upstream_qualified": sum(r["upstream_qualification"] for r in results),
        "execution": report["execution"],
        "data_quality_warnings": report["data_quality_warnings"]
    }, ensure_ascii=False, indent=2))
    print("V27 IS DIAGNOSTICS ONLY. NO PAPER OR LIVE EXECUTION.")


if __name__ == "__main__":
    main()
