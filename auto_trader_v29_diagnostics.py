"""V26: regime-aware diagnostics for the V29 research report.

This module does not place orders, write a paper ledger, or enable execution.
It ranks existing candidates by out-of-sample and transaction-cost robustness
and identifies which market-regime research should be investigated next.
"""
import json
import math
from datetime import datetime, timezone
from pathlib import Path

SOURCE = Path("auto_trader_v29_report.json")
OUTPUT = Path("auto_trader_v29_diagnostics_report.json")
COSTS = ("BASE", "MODERATE", "STRESS")
MIN_FOLDS = 3


def as_number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def mean(values):
    clean = [v for v in values if v is not None]
    return round(sum(clean) / len(clean), 4) if clean else None


def median(values):
    clean = sorted(v for v in values if v is not None)
    if not clean:
        return None
    mid = len(clean) // 2
    result = clean[mid] if len(clean) % 2 else (clean[mid - 1] + clean[mid]) / 2
    return round(result, 4)


def main():
    if not SOURCE.exists():
        raise SystemExit(f"Missing source report: {SOURCE}")
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 29:
        raise SystemExit("V26 requires a valid V29 report; refusing unknown schema")

    wf = data.get("walk_forward_fold_robustness")
    candidates = wf.get("candidates") if isinstance(wf, dict) else None
    cost_root = data.get("cost_sensitivity")
    if not isinstance(candidates, dict) or not candidates or not isinstance(cost_root, dict):
        raise SystemExit("V29 report is missing walk-forward or cost-sensitivity evidence")

    params = data.get("candidate_parameters", [])
    param_by_name = {
        row.get("name"): row for row in params
        if isinstance(row, dict) and isinstance(row.get("name"), str)
    } if isinstance(params, list) else {}

    rows = []
    for name, item in candidates.items():
        folds = item.get("folds", []) if isinstance(item, dict) else []
        if not isinstance(folds, list):
            folds = []
        fold_rows = []
        for fold in folds:
            if not isinstance(fold, dict):
                continue
            fold_rows.append({
                "train_fraction": as_number(fold.get("train_fraction")),
                "markets": as_number(fold.get("markets_tested")),
                "trades": as_number(fold.get("oos_trades")),
                "profit_factor": as_number(fold.get("pooled_profit_factor")),
                "win_rate_pct": as_number(fold.get("oos_win_rate_pct")),
                "return_pct": as_number(fold.get("average_oos_market_return_pct")),
                "excess_vs_buy_hold_pct": as_number(fold.get("excess_vs_fixed_exposure_buy_hold_pct")),
                "profitable_markets": as_number(fold.get("profitable_markets")),
                "max_drawdown_pct": as_number(fold.get("average_oos_max_drawdown_pct")),
            })

        cost_rows = {}
        for scenario in COSTS:
            scenario_root = cost_root.get(scenario, {})
            metric = scenario_root.get(name) if isinstance(scenario_root, dict) else None
            metric = metric if isinstance(metric, dict) else {}
            cost_rows[scenario] = {
                "profit_factor": as_number(metric.get("pooled_profit_factor")),
                "return_pct": as_number(metric.get("average_oos_market_return_pct")),
                "trades": as_number(metric.get("oos_trades")),
            }

        pfs = [f["profit_factor"] for f in fold_rows]
        returns = [f["return_pct"] for f in fold_rows]
        stress_pf = cost_rows["STRESS"]["profit_factor"]
        stress_return = cost_rows["STRESS"]["return_pct"]
        all_folds_positive = len(fold_rows) == MIN_FOLDS and all(
            f["profit_factor"] is not None and f["profit_factor"] > 1
            and f["return_pct"] is not None and f["return_pct"] > 0
            for f in fold_rows
        )
        stress_resilient = stress_pf is not None and stress_pf > 1 and stress_return is not None and stress_return > 0
        rows.append({
            "name": name,
            "kind": param_by_name.get(name, {}).get("kind", "unknown"),
            "fold_count": len(fold_rows),
            "folds": fold_rows,
            "mean_fold_profit_factor": mean(pfs),
            "median_fold_return_pct": median(returns),
            "mean_fold_return_pct": mean(returns),
            "mean_fold_drawdown_pct": mean([f["max_drawdown_pct"] for f in fold_rows]),
            "profitable_fold_count": sum(
                1 for f in fold_rows
                if f["profit_factor"] is not None and f["profit_factor"] > 1
                and f["return_pct"] is not None and f["return_pct"] > 0
            ),
            "cost_scenarios": cost_rows,
            "stress_resilient": stress_resilient,
            "all_folds_positive": all_folds_positive,
            "upstream_qualification": (
                data.get("qualification", {}).get(name) is True
                if isinstance(data.get("qualification"), dict) else False
            ),
        })

    # Rank for investigation only. Negative values remain visible; no candidate
    # is promoted to trading based on a relative rank.
    rows.sort(key=lambda r: (
        r["stress_resilient"],
        r["all_folds_positive"],
        r["cost_scenarios"]["STRESS"]["profit_factor"] if r["cost_scenarios"]["STRESS"]["profit_factor"] is not None else -999,
        r["median_fold_return_pct"] if r["median_fold_return_pct"] is not None else -999,
    ), reverse=True)

    kind_summary = {}
    for row in rows:
        kind = row["kind"]
        group = kind_summary.setdefault(kind, {"candidates": 0, "positive_stress": 0, "best_stress_pf": None, "best_median_return_pct": None})
        group["candidates"] += 1
        if row["stress_resilient"]:
            group["positive_stress"] += 1
        pf = row["cost_scenarios"]["STRESS"]["profit_factor"]
        ret = row["median_fold_return_pct"]
        if pf is not None and (group["best_stress_pf"] is None or pf > group["best_stress_pf"]):
            group["best_stress_pf"] = pf
        if ret is not None and (group["best_median_return_pct"] is None or ret > group["best_median_return_pct"]):
            group["best_median_return_pct"] = ret

    quality = data.get("history_quality", {})
    valid_markets = as_number(data.get("valid_markets"))
    qualified = [r["name"] for r in rows if r["upstream_qualification"]]
    report = {
        "version": 29,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "source_report": str(SOURCE),
        "source_generated_utc": data.get("generated_utc"),
        "status": "BLOCKED" if not qualified else "REQUIRES_SEPARATE_PAPER_REVIEW",
        "research_only": True,
        "candidate_count": len(rows),
        "valid_markets": valid_markets,
        "upstream_qualified_count": len(qualified),
        "stress_resilient_count": sum(1 for r in rows if r["stress_resilient"]),
        "all_folds_positive_count": sum(1 for r in rows if r["all_folds_positive"]),
        "history_quality_summary": {
            "reported_market_count": len(quality) if isinstance(quality, dict) else None,
            "valid_market_count": valid_markets,
            "note": "Review per-market history coverage and exclusions in the source report before interpreting cross-market results.",
        },
        "strategy_family_summary": kind_summary,
        "ranked_candidates_for_research_only": rows,
        "next_research_questions": [
            "Separate trend, range-bound, and high-volatility regimes using only information available at each decision candle.",
            "Report performance and trade counts independently for each regime; do not pool regimes to hide losses.",
            "Add a synchronized portfolio simulation with shared cash, position limits, exposure caps, and realistic order constraints.",
            "Use a final untouched chronological holdout after all design choices are frozen.",
            "Include delisted/inactive markets where historical data is available to reduce survivorship bias.",
        ],
        "execution": {
            "entries_enabled": False,
            "paper_orders": False,
            "real_trading": False,
            "withdrawals": False,
            "risk_lock": True,
        },
        "note": "Relative ranking is for research triage only. It is not evidence of profitability and cannot authorize paper or live execution.",
    }
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "version": 29,
        "status": report["status"],
        "candidates": len(rows),
        "upstream_qualified": len(qualified),
        "stress_resilient": report["stress_resilient_count"],
        "top_research_candidates": [
            {
                "name": r["name"],
                "kind": r["kind"],
                "stress_pf": r["cost_scenarios"]["STRESS"]["profit_factor"],
                "median_fold_return_pct": r["median_fold_return_pct"],
                "stress_return_pct": r["cost_scenarios"]["STRESS"]["return_pct"],
            } for r in rows[:10]
        ],
        "execution": report["execution"],
    }, ensure_ascii=False, indent=2))
    if not qualified:
        print("NO CANDIDATE QUALIFIED. ALL EXECUTION REMAINS LOCKED.")


if __name__ == "__main__":
    main()
