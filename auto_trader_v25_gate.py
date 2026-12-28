# V25 gate runner; fail-closed qualification only.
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
    value = row.get(key)
    if value is None or isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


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

    folds_root = data.get("walk_forward_fold_robustness", {}).get("candidates", {})
    costs_root = data.get("cost_sensitivity", {})
    if data.get("version") != 24 or not isinstance(folds_root, dict) or not folds_root:
        blocked("Unexpected V24 report schema/version")
        raise SystemExit(2)
    if data.get("real_trading") is not False or data.get("paper_orders") is not False:
        blocked("Upstream report does not prove execution is disabled")
        raise SystemExit(3)

    qualified, rejected = [], {}
    for name, candidate in folds_root.items():
        reasons = []
        folds = candidate.get("folds", []) if isinstance(candidate, dict) else []
        if len(folds) != 3:
            reasons.append("exactly three chronological folds are required")
        for index, fold in enumerate(folds):
            if not isinstance(fold, dict):
                reasons.append(f"fold {index + 1} is malformed")
                continue
            checks = (
                (number(fold, "markets_tested", 0) >= MIN_MARKETS, "insufficient market breadth"),
                (number(fold, "oos_trades", 0) >= MIN_TRADES_PER_FOLD, "insufficient OOS trades"),
                (number(fold, "pooled_profit_factor") is not None and number(fold, "pooled_profit_factor") >= MIN_PROFIT_FACTOR, "fold profit factor missing/below threshold"),
                (number(fold, "average_oos_market_return_pct") is not None and number(fold, "average_oos_market_return_pct") > 0, "fold return missing/not positive"),
                (number(fold, "profitable_markets", 0) >= MIN_PROFITABLE_MARKETS, "insufficient profitable markets"),
            )
            for passed, reason in checks:
                if not passed:
                    reasons.append(f"fold {index + 1}: {reason}")

        for cost_name in REQUIRED_COSTS:
            row = costs_root.get(cost_name, {}).get(name)
            if not isinstance(row, dict):
                reasons.append(f"missing {cost_name} cost evidence")
                continue
            pf = number(row, "pooled_profit_factor")
            avg = number(row, "average_oos_market_return_pct")
            if pf is None or pf < MIN_PROFIT_FACTOR:
                reasons.append(f"{cost_name}: profit factor missing/below threshold")
            if avg is None or avg <= 0:
                reasons.append(f"{cost_name}: average return missing/not positive")

        if data.get("qualification", {}).get(name) is not True:
            reasons.append("upstream qualification did not pass")
        if reasons:
            rejected[name] = sorted(set(reasons))
        else:
            qualified.append(name)

    passed = bool(qualified)
    report = {
        "version": 25,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "source_report": str(SOURCE),
        "status": "QUALIFIED_FOR_SEPARATE_PAPER_VALIDATION" if passed else "BLOCKED",
        "candidate_count": len(folds_root),
        "qualified_candidates": qualified,
        "rejected_candidates": rejected,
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
        "note": "This gate never enables execution. A pass only permits a separately reviewed paper-validation phase.",
    }
    save_report(report)
    if not passed:
        print("NO STRATEGY QUALIFIED. Execution remains locked.")
    return report


if __name__ == "__main__":
    main()
