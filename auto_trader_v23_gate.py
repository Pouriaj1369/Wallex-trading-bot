import json
from datetime import datetime, timezone
from pathlib import Path

SOURCE = Path("auto_trader_v22_report.json")
OUTPUT = Path("auto_trader_v23_gate_report.json")
MIN_MARKETS = 20
MIN_TRADES_PER_FOLD = 100
MIN_PROFIT_FACTOR = 1.15
MIN_POSITIVE_FOLDS = 3
MIN_PROFITABLE_MARKETS = 10
REQUIRED_COSTS = ("BASE", "MODERATE", "STRESS")


def fail_closed(reason):
    report = {
        "version": 23,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "status": "BLOCKED",
        "reason": reason,
        "qualified_candidates": [],
        "paper_orders": False,
        "real_trading": False,
        "withdrawals": False,
        "risk_lock": True,
    }
    OUTPUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return report


def main():
    if not SOURCE.exists():
        fail_closed("Missing V22 research report")
        raise SystemExit(2)
    try:
        data = json.loads(SOURCE.read_text(encoding="utf-8"))
    except Exception as exc:
        fail_closed(f"Unreadable V22 report: {exc}")
        raise SystemExit(2)

    folds_root = data.get("walk_forward_fold_robustness", {}).get("candidates", {})
    costs_root = data.get("cost_sensitivity", {})
    if data.get("version") != 22 or not folds_root:
        fail_closed("Unexpected V22 report schema/version")
        raise SystemExit(2)
    if data.get("real_trading") is not False or data.get("paper_orders") is not False:
        fail_closed("Upstream report does not prove execution is disabled")
        raise SystemExit(3)

    candidates = []
    rejected = {}
    for name, fold_data in folds_root.items():
        folds = fold_data.get("folds", [])
        reasons = []
        if len(folds) < MIN_POSITIVE_FOLDS:
            reasons.append("insufficient walk-forward folds")
        positive = 0
        for fold in folds:
            if fold.get("markets_tested", 0) < MIN_MARKETS:
                reasons.append("insufficient market breadth")
                break
            if fold.get("oos_trades", 0) < MIN_TRADES_PER_FOLD:
                reasons.append("insufficient trades")
                break
            if fold.get("pooled_profit_factor", 0) < MIN_PROFIT_FACTOR:
                reasons.append("fold profit factor below threshold")
                break
            if fold.get("average_oos_market_return_pct", -999) <= 0:
                reasons.append("fold return is not positive")
                break
            if fold.get("profitable_markets", 0) < MIN_PROFITABLE_MARKETS:
                reasons.append("insufficient profitable markets")
                break
            positive += 1
        if positive < MIN_POSITIVE_FOLDS:
            reasons.append("not all independent chronological checks passed")

        for cost_name in REQUIRED_COSTS:
            row = costs_root.get(cost_name, {}).get(name)
            if not isinstance(row, dict):
                reasons.append(f"missing {cost_name} cost evidence")
                continue
            if row.get("pooled_profit_factor", 0) < MIN_PROFIT_FACTOR:
                reasons.append(f"{cost_name} profit factor below threshold")
            if row.get("average_oos_market_return_pct", -999) <= 0:
                reasons.append(f"{cost_name} return is not positive")
        if data.get("qualification", {}).get(name) is not True:
            reasons.append("upstream qualification did not pass")

        if not reasons:
            candidates.append(name)
        else:
            rejected[name] = sorted(set(reasons))

    passed = bool(candidates)
    report = {
        "version": 23,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "source_report": str(SOURCE),
        "status": "QUALIFIED_FOR_SEPARATE_PAPER_VALIDATION" if passed else "BLOCKED",
        "candidates": len(folds_root),
        "qualified_candidates": candidates,
        "rejected_candidates": rejected,
        "criteria": {
            "minimum_markets_per_fold": MIN_MARKETS,
            "minimum_trades_per_fold": MIN_TRADES_PER_FOLD,
            "minimum_profit_factor": MIN_PROFIT_FACTOR,
            "minimum_positive_folds": MIN_POSITIVE_FOLDS,
            "minimum_profitable_markets": MIN_PROFITABLE_MARKETS,
            "required_cost_scenarios": list(REQUIRED_COSTS),
        },
        "paper_orders": False,
        "real_trading": False,
        "withdrawals": False,
        "risk_lock": True,
        "note": "This gate never enables execution. A pass only permits a separately reviewed paper-validation phase.",
    }
    OUTPUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("status", "candidates", "qualified_candidates", "paper_orders", "real_trading", "risk_lock")}, indent=2))
    print(f"V23 report saved: {OUTPUT}")
    if not passed:
        print("NO STRATEGY QUALIFIED. Execution remains locked.")
    return report


if __name__ == "__main__":
    main()
