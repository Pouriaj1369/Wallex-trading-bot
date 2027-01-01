"""Read-only recovery review for the V4 paper ledger. Never changes trading state."""
import json
import math
from datetime import datetime, timezone
from pathlib import Path

CONFIG = Path("risk_config.json")
STATE = Path("auto_trader_v4_state.json")
OUTPUT = Path("wallex_recovery_review_report.json")


def finite(value, label):
    if isinstance(value, bool):
        raise ValueError(f"{label} must be numeric")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} is missing or not numeric")
    if not math.isfinite(result):
        raise ValueError(f"{label} is not finite")
    return result


def build_report(config, state):
    initial = finite(state.get("initial_tmn"), "initial_tmn")
    cash = finite(state.get("cash_tmn"), "cash_tmn")
    hard_limit = finite(config.get("paper_max_total_drawdown_tmn"), "paper_max_total_drawdown_tmn")
    history = state.get("trade_history")
    if not isinstance(history, list):
        raise ValueError("trade_history must be a list")

    sells = [row for row in history if isinstance(row, dict) and row.get("action") == "PAPER_SELL"]
    buys = [row for row in history if isinstance(row, dict) and row.get("action") == "PAPER_BUY"]
    profits = [finite(row.get("profit_tmn"), "sell profit_tmn") for row in sells]
    wins = [p for p in profits if p > 0]
    losses = [p for p in profits if p < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    realized_pnl = sum(profits)
    drawdown = max(0.0, initial - cash)
    reconciliation_error = abs(drawdown + realized_pnl)
    stop_rows = [row for row in sells if row.get("reason") == "STOP_LOSS"]
    oversized_stops = [
        {"symbol": row.get("symbol"), "net_percent": row.get("net_percent"),
         "profit_tmn": row.get("profit_tmn"), "time": row.get("time")}
        for row in stop_rows
        if finite(row.get("net_percent", 0), "net_percent") < -finite(config.get("stop_loss_percent"), "stop_loss_percent") * 1.5
    ]

    failures = []
    if config.get("trading_enabled") is not False:
        failures.append("Real trading must remain disabled")
    if config.get("withdrawals_enabled") is not False:
        failures.append("Withdrawals must remain disabled")
    if config.get("emergency_stop") is not True:
        failures.append("Emergency stop must remain enabled")
    if reconciliation_error > 1.0:
        failures.append(f"Paper ledger does not reconcile (error {reconciliation_error:.2f} TMN)")
    if drawdown >= hard_limit and state.get("risk_lock") is not True:
        failures.append("Hard drawdown limit breached without active risk lock")

    locked = state.get("risk_lock") is True
    status = "FAIL" if failures else ("BLOCKED_REVIEW_REQUIRED" if locked or drawdown >= hard_limit else "PAPER_REVIEW_ONLY")
    return {
        "version": 1,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "summary": {
            "initial_tmn": round(initial, 2),
            "cash_tmn": round(cash, 2),
            "equity_tmn": round(cash, 2),
            "drawdown_tmn": round(drawdown, 2),
            "hard_drawdown_limit_tmn": round(hard_limit, 2),
            "drawdown_limit_breached": drawdown >= hard_limit,
            "risk_lock": locked,
            "paper_buys": len(buys),
            "paper_sells": len(sells),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate_pct": round(len(wins) / len(profits) * 100, 2) if profits else 0.0,
            "realized_net_pnl_tmn": round(realized_pnl, 2),
            "profit_factor": round(gross_profit / gross_loss, 3) if gross_loss else (None if not profits else "infinite"),
            "ledger_reconciliation_error_tmn": round(reconciliation_error, 2),
            "stop_loss_exits": len(stop_rows),
            "stop_losses_beyond_1_5x_configured_limit": len(oversized_stops),
        },
        "largest_stop_loss_exits": sorted(oversized_stops, key=lambda x: finite(x["profit_tmn"], "profit_tmn"))[:10],
        "failures": failures,
        "execution": {"paper_orders": False, "real_trading": False, "withdrawals": False, "risk_lock_reset": False},
        "required_action": "Keep entries locked. Review the losing paper strategy and gap/slippage losses; do not reset the lock or enable live execution from this report."
    }


def main():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    state = json.loads(STATE.read_text(encoding="utf-8"))
    report = build_report(config, state)
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["failures"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
