# V25 gate runner; fail-closed qualification only.
# Diagnostics are explicit: observed weak metrics are never mislabeled as missing.
import json
from datetime import datetime, timezone
from pathlib import Path

SOURCE = Path("auto_trader_v24_report.json")
OUTPUT = Path("auto_trader_v25_gate_report.json")
MIN_MARKETS = 20
MIN_TRADES_PER_FOLD = 30
MIN_PROFIT_FACTOR = 1.15
MIN_PROFITABLE_MARKETS = 8
REQUIRED_COSTS = ("BASE", "MODERATE", "STRESS")


def number(row, key, default=None):
    if not isinstance(row, dict):
        return default
    value = row.get(key)
    if value is None or isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def metric_text(value, suffix=""):
    return "missing" if value is None else f"{value:.3f}{suffix}"


def save_report(report):
    OUTPUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


def blocked(reason):
    report = {
        "version": 25,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "status": "BLOCKED",
        "reason": reason,
        "qualified_candidates": [],
        "paper_orders": False,
        "real_trading": False,
        "withdrawals": False,
        "risk_lock": True,
    }
    save_report(report)
    return report


def main():
    if not SOURCE.exists():
        blocked("Missing V24 four-hour research report")
        raise SystemExit(2)
    try:
        data = json.loads(SOURCE.read_text(encoding="utf-8"))
    except Exception as exc:
        blocked(f"Unreadable V24 report: {exc}")
        raise SystemExit(2)

    if not isinstance(data, dict):
        blocked("V24 report root must be a JSON object")
        raise SystemExit(2)
    walk_forward = data.get("walk_forward_fold_robustness")
    folds_root = walk_forward.get("candidates") if isinstance(walk_forward, dict) else None
    costs_root = data.get("cost_sensitivity")
    if data.get("version") != 24 or not isinstance(folds_root, dict) or not folds_root:
        blocked("Unexpected V24 report schema/version")
        raise SystemExit(2)
    if not isinstance(costs_root, dict):
        blocked("Missing or malformed V24 cost-sensitivity evidence")
        raise SystemExit(2)
    if data.get("real_trading") is not False or data.get("paper_orders") is not False:
        blocked("Upstream report does not prove execution is disabled")
        raise SystemExit(3)

    qualified, rejected, observed = [], {}, {}
    for name, candidate in folds_root.items():
        reasons = []
        folds = candidate.get("folds", []) if isinstance(candidate, dict) else []
        fold_metrics = []
        if not isinstance(folds, list) or len(folds) != 3:
            reasons.append("exactly three chronological folds are required")
            folds = folds if isinstance(folds, list) else []

        for index, fold in enumerate(folds):
            if not isinstance(fold, dict):
                reasons.append(f"fold {index + 1}: malformed evidence")
                fold_metrics.append({"fold": index + 1, "malformed": True})
                continue

            markets = number(fold, "markets_tested")
            trades = number(fold, "oos_trades")
            pf = number(fold, "pooled_profit_factor")
            avg = number(fold, "average_oos_market_return_pct")
            profitable = number(fold, "profitable_markets")
            fold_metrics.append({
                "fold": index + 1,
                "markets_tested": markets,
                "oos_trades": trades,
                "profit_factor": pf,
                "average_oos_return_pct": avg,
                "profitable_markets": profitable,
            })

            if markets is None or markets < MIN_MARKETS:
                reasons.append(f"fold {index + 1}: market breadth {metric_text(markets)} below {MIN_MARKETS}")
            if trades is None or trades < MIN_TRADES_PER_FOLD:
                reasons.append(f"fold {index + 1}: OOS trades {metric_text(trades)} below {MIN_TRADES_PER_FOLD}")
            if pf is None:
                reasons.append(f"fold {index + 1}: profit factor is missing")
            elif pf < MIN_PROFIT_FACTOR:
                reasons.append(f"fold {index + 1}: profit factor {pf:.3f} below {MIN_PROFIT_FACTOR:.2f}")
            if avg is None:
                reasons.append(f"fold {index + 1}: average OOS return is missing")
            elif avg <= 0:
                reasons.append(f"fold {index + 1}: average OOS return {avg:.3f}% is not positive")
            if profitable is None or profitable < MIN_PROFITABLE_MARKETS:
                reasons.append(f"fold {index + 1}: profitable markets {metric_text(profitable)} below {MIN_PROFITABLE_MARKETS}")

        cost_metrics = {}
        for cost_name in REQUIRED_COSTS:
            scenario = costs_root.get(cost_name, {})
            row = scenario.get(name) if isinstance(scenario, dict) else None
            if not isinstance(row, dict):
                reasons.append(f"missing {cost_name} cost evidence")
                cost_metrics[cost_name] = {"profit_factor": None, "average_oos_return_pct": None}
                continue

            pf = number(row, "pooled_profit_factor")
            avg = number(row, "average_oos_market_return_pct")
            cost_metrics[cost_name] = {"profit_factor": pf, "average_oos_return_pct": avg}
            if pf is None:
                reasons.append(f"{cost_name}: profit factor is missing")
            elif pf < MIN_PROFIT_FACTOR:
                reasons.append(f"{cost_name}: profit factor {pf:.3f} below {MIN_PROFIT_FACTOR:.2f}")
            if avg is None:
                reasons.append(f"{cost_name}: average OOS return is missing")
            elif avg <= 0:
                reasons.append(f"{cost_name}: average OOS return {avg:.3f}% is not positive")

        upstream_pass = isinstance(data.get("qualification"), dict) and data["qualification"].get(name) is True
        if not upstream_pass:
            reasons.append("upstream qualification did not pass")

        observed[name] = {
            "folds": fold_metrics,
            "cost_scenarios": cost_metrics,
            "upstream_qualification": upstream_pass,
            "rejection_count": len(set(reasons)),
        }
        if reasons:
            rejected[name] = sorted(set(reasons))
        else:
            qualified.append(name)

    failure_counts = {}
    for reasons in rejected.values():
        for reason in reasons:
            category = reason.split(":", 1)[-1].strip()
            key = category.split(" ")[0] if ":" not in reason else reason.split(":", 1)[0]
            failure_counts[key] = failure_counts.get(key, 0) + 1

    report = {
        "version": 25,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "source_report": str(SOURCE),
        "status": "QUALIFIED_FOR_SEPARATE_PAPER_VALIDATION" if qualified else "BLOCKED",
        "candidate_count": len(folds_root),
        "qualified_candidates": qualified,
        "rejected_candidates": rejected,
        "observed_metrics": observed,
        "failure_category_counts": failure_counts,
        "criteria": {
            "minimum_markets_per_fold": MIN_MARKETS,
            "minimum_trades_per_fold": MIN_TRADES_PER_FOLD,
            "minimum_profit_factor": MIN_PROFIT_FACTOR,
            "required_chronological_folds": 3,
            "minimum_profitable_markets": MIN_PROFITABLE_MARKETS,
            "required_cost_scenarios": list(REQUIRED_COSTS),
        },
        "paper_orders": False,
        "real_trading": False,
        "withdrawals": False,
        "risk_lock": True,
        "note": "This gate never enables execution. A pass only permits a separately reviewed paper-validation phase. Thresholds are not relaxed to force a pass.",
    }
    save_report(report)
    if not qualified:
        print("NO STRATEGY QUALIFIED. Execution remains locked.")
    return report


if __name__ == "__main__":
    main()
