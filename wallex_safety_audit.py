"""Fail-closed safety audit for Wallex research and paper-trading state.

This audit never places, modifies, or cancels exchange orders.
"""
import json
import math
from datetime import datetime, timezone
from pathlib import Path

CONFIG = Path("risk_config.json")
V4_STATE = Path("auto_trader_v4_state.json")
V9_STATE = Path("auto_trader_v9_state.json")
OUTPUT = Path("wallex_safety_audit_report.json")


def load_json(path):
    if not path.exists():
        raise RuntimeError(f"Required file missing: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError(f"Invalid JSON object: {path}")
    return value


def finite_number(value, label):
    if isinstance(value, bool):
        raise RuntimeError(f"{label} must be numeric")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise RuntimeError(f"{label} is missing or not numeric")
    if not math.isfinite(result):
        raise RuntimeError(f"{label} is not finite")
    return result


def drawdown_blocker(drawdown, hard_limit):
    if drawdown >= hard_limit:
        return (
            f"V4 drawdown {drawdown:.2f} TMN reached/exceeded "
            f"hard limit {hard_limit:.2f} TMN; keep entries locked pending manual review"
        )
    return None


def classify_status(failures, blockers, v4_locked):
    if failures:
        return "FAIL"
    if blockers:
        return "BLOCKED"
    return "PASS_LOCKED" if v4_locked else "PASS"


def audit_exit_code(failures, blockers):
    """Expected, correctly enforced risk blockers are not CI code defects."""
    return 1 if failures else 0


def main():
    config = load_json(CONFIG)
    v4 = load_json(V4_STATE)
    v9 = load_json(V9_STATE)
    failures = []
    blockers = []

    for key, expected in (
        ("trading_enabled", False),
        ("withdrawals_enabled", False),
        ("emergency_stop", True),
        ("require_manual_approval", True),
    ):
        if config.get(key) is not expected:
            failures.append(f"risk_config.{key} must be {expected}")

    max_order = finite_number(config.get("max_order_tmn"), "max_order_tmn")
    max_positions = finite_number(config.get("max_open_positions"), "max_open_positions")
    max_drawdown = finite_number(config.get("paper_max_total_drawdown_tmn"), "paper_max_total_drawdown_tmn")
    daily_loss = finite_number(config.get("max_daily_loss_tmn"), "max_daily_loss_tmn")
    stop_loss_pct = finite_number(config.get("stop_loss_percent"), "stop_loss_percent")
    entry_pause = finite_number(config.get("paper_entry_pause_drawdown_tmn"), "paper_entry_pause_drawdown_tmn")
    if max_order > 100000:
        failures.append("max_order_tmn exceeds 100,000 TMN")
    if max_positions > 1:
        failures.append("max_open_positions exceeds 1")
    if max_drawdown <= 0:
        failures.append("paper_max_total_drawdown_tmn must be positive")
    if daily_loss <= 0:
        failures.append("max_daily_loss_tmn must be positive")
    if not 0 < stop_loss_pct <= 10:
        failures.append("stop_loss_percent must be greater than 0 and no more than 10")
    if not 0 < entry_pause <= max_drawdown:
        failures.append("paper_entry_pause_drawdown_tmn must be positive and no greater than the hard drawdown limit")

    initial = finite_number(v4.get("initial_tmn"), "V4 initial_tmn")
    cash = finite_number(v4.get("cash_tmn"), "V4 cash_tmn")
    positions = v4.get("positions")
    if not isinstance(positions, dict):
        failures.append("V4 positions must be an object")
        positions = {}
    equity = cash
    for symbol, position in positions.items():
        if not isinstance(position, dict) or position.get("quote") != "TMN":
            failures.append(f"V4 position {symbol} has unsupported or malformed quote")
            continue
        quantity = finite_number(position.get("quantity"), f"{symbol} quantity")
        mark = finite_number(position.get("buy_price"), f"{symbol} buy_price")
        equity += quantity * mark
    drawdown = max(0.0, initial - equity)
    v4_locked = v4.get("risk_lock") is True
    if drawdown >= max_drawdown:
        blockers.append(drawdown_blocker(drawdown, max_drawdown))
    if drawdown >= max_drawdown and not v4_locked:
        failures.append("V4 drawdown exceeds hard limit but risk_lock is not true")

    for key in ("entries_enabled", "real_trading", "withdrawals"):
        if v9.get(key) is not False:
            failures.append(f"V9 {key} must be false")
    if v9.get("risk_lock") is not True:
        failures.append("V9 risk_lock must remain true")
    qualifications = v9.get("strategy_qualification")
    if not isinstance(qualifications, dict) or not qualifications or any(value is not False for value in qualifications.values()):
        failures.append("V9 must contain explicit false qualification results for every tested strategy")

    report = {
        "version": 1,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "status": classify_status(failures, blockers, v4_locked),
        "checks": {
            "real_trading_disabled": config.get("trading_enabled") is False,
            "withdrawals_disabled": config.get("withdrawals_enabled") is False,
            "emergency_stop_on": config.get("emergency_stop") is True,
            "manual_approval_required": config.get("require_manual_approval") is True,
            "v4_risk_lock": v4_locked,
            "v4_equity_tmn": round(equity, 2),
            "v4_drawdown_tmn": round(drawdown, 2),
            "v4_hard_drawdown_limit_tmn": max_drawdown,
            "daily_loss_limit_tmn": daily_loss,
            "stop_loss_percent": stop_loss_pct,
            "entry_pause_drawdown_tmn": entry_pause,
            "max_order_tmn": max_order,
            "max_open_positions": int(max_positions),
            "v4_drawdown_limit_breached": drawdown >= max_drawdown,
            "v9_entries_disabled": v9.get("entries_enabled") is False,
            "v9_strategies_unqualified": isinstance(qualifications, dict) and bool(qualifications) and all(v is False for v in qualifications.values()),
        },
        "failures": failures,
        "blockers": blockers,
        "execution": {
            "paper_orders": False,
            "real_trading": False,
            "withdrawals": False,
            "risk_lock": v4_locked and v9.get("risk_lock") is True,
        },
        "note": "Audit only. It does not reset risk locks or enable execution.",
    }
    OUTPUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    if failures:
        raise SystemExit(audit_exit_code(failures, blockers))
    if blockers:
        print("AUDIT RESULT: BLOCKED - risk lock remains active; manual review required.")
    else:
        print("AUDIT RESULT: PASS")
    raise SystemExit(audit_exit_code(failures, blockers))


if __name__ == "__main__":
    main()
