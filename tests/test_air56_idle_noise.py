import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from audit_air56_idle_noise import compare_read_rates, crosses, describe, phases


class IdleNoiseTests(unittest.TestCase):
    def test_interleaved_speeds_include_timer_wrap_and_outlier(self):
        batches = [dict(swd_khz=speed, pairs=[(33088, 33104)]*4,
                        stamp=[2**32-340, 340]) for speed in [8000, 1000, 1000, 8000]]
        batches[2]["pairs"][0] = (34976, 35024)
        report = compare_read_rates(batches)["by_khz"]
        self.assertEqual(report["1000"]["median_us_per_read"], 1)
        self.assertEqual(report["1000"]["projected_trips"], 1)
        self.assertEqual(report["8000"]["projected_trips"], 0)
        self.assertEqual(report["1000"]["max_abs_sum_lsb12"], 238)
        for bad in (batches[:-1], batches[1:]+batches[:1]):
            with self.assertRaises(ValueError):
                compare_read_rates(bad)
        batches[0]["pairs"].pop()
        with self.assertRaises(ValueError):
            compare_read_rates(batches)

    def test_idle_pairs_reconstruct_an_apparent_u_trip(self):
        baseline = (33088, 33104)
        actual = [(34976, 35024), (34432, 34368)]
        result = describe([baseline, actual[0], baseline, actual[1], baseline])
        self.assertEqual(result["projected_trips"], [1, 3])
        self.assertAlmostEqual(result["max_abs_nominal_A"][0], 2.28271484)
        for pair in actual:
            u, v, w = phases(pair, (33106, 33102))
            self.assertTrue(abs(u) > 2252 > max(abs(v), abs(w)))
            self.assertTrue(crosses((u, v, w)))
            self.assertEqual(u + v + w, 0)

    def test_phase_and_vector_criteria(self):
        self.assertFalse(crosses((2252, -1126, -1126)))
        self.assertTrue(crosses((2253, -1126, -1127)))
        self.assertTrue(crosses((0, -2000, 2000)))
        self.assertFalse(crosses((0, -1000, 1000)))

    def test_idle_is_not_calibration(self):
        self.assertEqual(describe([(32000, 32000)] * 5)["projected_trips"], [])
        self.assertTrue(crosses(phases((32000, 32000), (33200, 33200))))
        with self.assertRaises(ValueError):
            describe([])
