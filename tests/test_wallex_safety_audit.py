import unittest

import wallex_safety_audit as audit


class SafetyAuditTests(unittest.TestCase):
    def test_expected_active_risk_blocker_is_not_a_ci_code_failure(self):
        blocker = audit.drawdown_blocker(129743.71, 75000.0)
        self.assertEqual(audit.audit_exit_code([], [blocker]), 0)

    def test_configuration_or_integrity_failure_fails_ci(self):
        self.assertEqual(audit.audit_exit_code(["risk_config mismatch"], []), 1)

    def test_drawdown_at_hard_limit_is_a_blocker(self):
        blocker = audit.drawdown_blocker(75000.0, 75000.0)
        self.assertIsNotNone(blocker)
        self.assertIn("keep entries locked", blocker)

    def test_drawdown_above_hard_limit_is_a_blocker(self):
        blocker = audit.drawdown_blocker(129743.71, 75000.0)
        self.assertIsNotNone(blocker)
        self.assertIn("129743.71", blocker)
        self.assertIn("75000.00", blocker)

    def test_drawdown_below_hard_limit_is_not_a_blocker(self):
        self.assertIsNone(audit.drawdown_blocker(74999.99, 75000.0))

    def test_breach_with_active_lock_is_blocked_not_pass_locked(self):
        blocker = audit.drawdown_blocker(129743.71, 75000.0)
        self.assertEqual(audit.classify_status([], [blocker], True), "BLOCKED")

    def test_unlocked_breach_is_a_hard_failure(self):
        blocker = audit.drawdown_blocker(129743.71, 75000.0)
        self.assertEqual(
            audit.classify_status(["risk lock missing"], [blocker], False),
            "FAIL",
        )

    def test_locked_but_within_limit_is_pass_locked(self):
        self.assertEqual(audit.classify_status([], [], True), "PASS_LOCKED")


if __name__ == "__main__":
    unittest.main()
