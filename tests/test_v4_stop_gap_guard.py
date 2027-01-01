import unittest

import auto_trader_v4 as v4


class V4StopGapGuardTests(unittest.TestCase):
    def test_normal_stop_loss_does_not_trigger_gap_lock(self):
        self.assertFalse(v4.stop_gap_exceeded(-0.015))
        self.assertFalse(v4.stop_gap_exceeded(-0.020))

    def test_material_stop_overshoot_triggers_gap_lock(self):
        self.assertTrue(v4.stop_gap_exceeded(-0.0225))
        self.assertTrue(v4.stop_gap_exceeded(-0.13))

    def test_custom_stop_threshold_scales_gap_guard(self):
        self.assertFalse(v4.stop_gap_exceeded(-0.029, stop_loss=0.02))
        self.assertTrue(v4.stop_gap_exceeded(-0.0301, stop_loss=0.02))


if __name__ == "__main__":
    unittest.main()
