"""Synthetic edge lists only. No driver, motion controller or analyzer needed."""
import io
import unittest

from tools.t3d_stepdir_check import analyze


def trace(n=32768, change=False, period=1100, idle=0, tail=480000):
    rows = ["Time [s],Channel 0,Channel 1", f"0,{idle},0"]
    direction = 0
    for i in range(n):
        direction = int(change and i >= n // 2)
        t = 480000 + period * i
        rows.append(f"{t/24e6:.10f},{1-idle},{direction}")
        rows.append(f"{(t+120)/24e6:.10f},{idle},{direction}")
    rows.append(f"{(480000+period*n+tail)/24e6:.10f},{idle},{direction}")
    return io.StringIO("\n".join(rows))


class StepDirTests(unittest.TestCase):
    def test_quarter_turn(self):
        for idle in (0, 1):
            report = analyze(trace(idle=idle), 24e6)
            self.assertTrue(report["waveform_matches"])
            self.assertEqual(report["rising"], 32768)
            self.assertEqual(report["falling"], 32768)
            self.assertAlmostEqual(report["nominal_limit_hz"], 21845.333333, places=5)

    def test_faults(self):
        for options, fault in [
                (dict(n=0), "pulse_count"), (dict(n=32767), "pulse_count"),
                (dict(n=32769), "pulse_count"), (dict(change=True), "direction_change"),
                (dict(period=960), "short_period"),
                (dict(tail=1), "incomplete_or_no_idle_margin")]:
            with self.subTest(**options):
                report = analyze(trace(**options), 24e6)
                self.assertFalse(report["waveform_matches"])
                self.assertIn(fault, report["faults"])

    def test_bad_input(self):
        for raw in ("", "Time [s],Channel 0,Channel 1\n0,0,1\n1,2,1",
                    "Time [s],Channel 0,Channel 1\n1,0,1\n0,1,1"):
            with self.assertRaises(ValueError):
                analyze(io.StringIO(raw), 24e6)
