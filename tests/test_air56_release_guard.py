"""Regression cases for the AIR56 pre-flash gate. Never opens a board."""

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from air56_release_guard import (
    check_report,
    diagnostic_blocker,
    live_diagnostic_ok,
    verify_tick_interval,
)

PAIR = (2026121503, 2026121502)


class ReleaseCheck(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)

        def inventory(directory, names):
            result = {}
            for name in names:
                file = directory / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(name.encode())
                result[name] = hashlib.sha256(file.read_bytes()).hexdigest()
            return result

        self.report = dict(
            pair=list(PAIR),
            passed=True,
            protections_unchanged=True,
            current_limit_A=1.35,
            ADC_age_limit_us=2000,
            DWT_limit=4000,
            packet_tests=dict(
                legacy_1501_failure_reproduced=True,
                legacy_decoder_cases=67081,
                local_stop_checks=66,
                elf_fault_cases=13,
                rpc_roundtrips=30,
                rejected_frames=13,
                invalid_hmi_cases=6,
            ),
            scheduled_off_test=dict(cases=64, iterations=512, pwm_interlock=True),
            software_interlocks_checked=True,
            adc_timeout_checked=True,
            first_break_preserved=True,
            archive_defers_ack_for_page_315=True,
            PC_scalar_5=dict(timer=True, stop_ms=5000),
            PC_scalar_50=dict(
                timer=True, stop_ms=22000, points=[dict(frequency_Hz=50)]
            ),
            inputs=inventory(
                self.root,
                [
                    "UNOQ_MOTOR/UNOQ_MOTOR.ino",
                    "UNOQ_MOTOR/air56_live_faults.h",
                    "web_hmi/server.py",
                ],
            ),
            images_sha256=inventory(
                self.root / "image",
                ["ACIM-AIR56B2-LSO_FOC." + k for k in ["elf", "bin", "hex"]]
                + ["UNOQ-LSO_CAPTURE.elf-zsk.bin"],
            ),
        )

    def test_require_every_check(self):
        check_report(self.report, PAIR, self.root)
        for k in self.report:
            with self.subTest(field=k), self.assertRaises(RuntimeError):
                check_report(
                    {a: b for a, b in self.report.items() if a != k}, PAIR, self.root
                )
        for k in self.report["packet_tests"]:
            r = copy.deepcopy(self.report)
            r["packet_tests"][k] = 0
            with self.subTest(test=k), self.assertRaises(RuntimeError):
                check_report(r, PAIR, self.root)

    def test_changed_files(self):
        for base, k in [(self.root, "inputs"), (self.root / "image", "images_sha256")]:
            for path in self.report[k]:
                file = base / path
                content = file.read_bytes()
                file.write_bytes(content + b"x")
                with self.subTest(path=path), self.assertRaises(RuntimeError):
                    check_report(self.report, PAIR, self.root)
                file.write_bytes(content)

    def test_post_flash_latch_is_not_missing_telemetry(self):
        state = dict(
            mc_diag_valid=1,
            mc_fault_live_mask_available=True,
            mc_fault_mask_scope="live_and_occurred",
            mc_age_ms=11,
            mc_live_reply_sequence=19,
            bp_seq=19,
            mc_confirmed_algorithm="FOC",
            bp_fault=2,
            mc_fault_reason=16,
            mc_fault_current_mask=4,
            mc_fault_occurred_mask=4,
        )
        self.assertEqual(diagnostic_blocker(state), "UART_LINK_LATCH")
        self.assertFalse(live_diagnostic_ok(state))
        stop = dict(state, bp_fault=3, mc_fault_reason=4)
        self.assertEqual(diagnostic_blocker(stop), "ESTOP")
        self.assertFalse(live_diagnostic_ok(stop))
        for delta in [dict(mc_age_ms=300), dict(mc_fault_reason=8), dict(bp_seq=20)]:
            self.assertIn("inconsistent", diagnostic_blocker(dict(state, **delta)))

    def test_swd_boot_continuity(self):
        def point(tick, ms):
            return dict(tick=tick, read_start_ms=ms, read_end_ms=ms + 120)

        self.assertEqual(
            verify_tick_interval(point(73063, 0), point(103128, 30065)), 30065
        )
        self.assertEqual(
            verify_tick_interval(point(2**32 - 200, 0), point(100, 300)), 300
        )
        for tick in (73063, 1930961, 2000000):
            with self.subTest(tick=tick), self.assertRaises(RuntimeError):
                verify_tick_interval(point(1930961, 0), point(tick, 110000))

    def test_telemetry(self):
        s = dict(
            mc_diag_valid=1,
            mc_fault_live_mask_available=True,
            mc_fault_mask_scope="live_and_occurred",
            mc_age_ms=31,
            mc_live_reply_sequence=255,
            bp_seq=255,
            mc_confirmed_algorithm="FOC",
            bp_fault=5,
            mc_fault_reason=8,
            mc_fault_current_mask=4,
            mc_fault_occurred_mask=4,
        )
        self.assertTrue(live_diagnostic_ok(s))
        self.assertTrue(live_diagnostic_ok(dict(s, mc_fault_current_mask=0)))
        self.assertTrue(
            live_diagnostic_ok(
                dict(
                    s,
                    mc_fault_current_mask=0,
                    mc_fault_occurred_mask=0,
                    bp_fault=0,
                    mc_fault_reason=0,
                )
            )
        )
        for delta in [
            dict(mc_diag_valid=0),
            dict(mc_age_ms=300),
            dict(mc_age_ms=-1),
            dict(bp_seq=0),
            dict(mc_fault_current_mask=0, mc_fault_occurred_mask=0),
            dict(bp_fault=0),
            dict(mc_confirmed_algorithm=None),
        ]:
            with self.subTest(delta=delta):
                self.assertFalse(live_diagnostic_ok(dict(s, **delta)))


if __name__ == "__main__":
    unittest.main()
