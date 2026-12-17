"""Fail closed on missing AIR56 release evidence or unavailable post-install telemetry."""

import hashlib
from pathlib import Path


def require(condition, label):
    if not condition:
        raise RuntimeError("AIR56 release blocked: " + label)


def require_web_preflight(result):
    require(isinstance(result, dict) and result.get("server_verified") is True,
            "candidate server verification failed before programming")
    require(result.get("calibration_valid_for_pair") is True,
            "Vbus calibration mismatch before programming")


def check_report(report, pair, folder):
    require(__debug__, "run Python without -O")
    require(
        report.get("pair") == list(pair) and report.get("passed") is True,
        "unverified identity",
    )
    require(
        report.get("current_limit_A") == 1.35
        and report.get("DWT_limit") == 4000
        and report.get("ADC_age_limit_us") == 2000
        and report.get("protections_unchanged") is True,
        "limits",
    )
    tests = report.get("packet_tests") or {}
    require(
        tests.get("legacy_1501_failure_reproduced") is True, "negative control missing"
    )
    for key, n in [
        ("legacy_decoder_cases", 67081),
        ("local_stop_checks", 66),
        ("elf_fault_cases", 13),
        ("rpc_roundtrips", 30),
        ("rejected_frames", 13),
        ("invalid_hmi_cases", 6),
    ]:
        require(type(tests.get(key)) is int and tests[key] >= n, key)
    for key in (
        "archive_defers_ack_for_page_315",
        "first_break_preserved",
        "software_interlocks_checked",
        "adc_timeout_checked",
    ):
        require(report.get(key) is True, key)
    sched = report.get("scheduled_off_test") or {}
    require(
        sched.get("cases") == 64
        and sched.get("iterations") == 512
        and sched.get("pwm_interlock") is True,
        "OFF scheduling",
    )
    for key, ms in [("PC_scalar_5", 5000), ("PC_scalar_50", 22000)]:
        result = report.get(key) or {}
        require(result.get("timer") is True and result.get("stop_ms") == ms, key)
    require(
        any(p.get("frequency_Hz") == 50 for p in report["PC_scalar_50"]["points"]),
        "50 Hz reference",
    )
    inputs = report.get("inputs") or {}
    require(
        {
            "UNOQ_MOTOR/UNOQ_MOTOR.ino",
            "UNOQ_MOTOR/air56_live_faults.h",
            "web_hmi/server.py",
        }
        <= inputs.keys(),
        "source inventory",
    )
    for k, v in inputs.items():
        path = Path(folder) / k
        require(
            path.resolve().is_relative_to(Path(folder).resolve())
            and path.is_file()
            and hashlib.sha256(path.read_bytes()).hexdigest() == v,
            k,
        )
    for k in (
        "ACIM-AIR56B2-LSO_FOC.bin",
        "ACIM-AIR56B2-LSO_FOC.elf",
        "ACIM-AIR56B2-LSO_FOC.hex",
        "UNOQ-LSO_CAPTURE.elf-zsk.bin",
    ):
        require(
            hashlib.sha256((Path(folder) / "image" / k).read_bytes()).hexdigest()
            == report.get("images_sha256", {}).get(k),
            k,
        )


def diagnostic_blocker(state):
    """Distinguish a valid fault report from a missing reply. Neither passes."""
    code = state.get("bp_fault")
    masks = [state.get("mc_fault_current_mask"), state.get("mc_fault_occurred_mask")]
    if not (
        type(state.get("mc_diag_valid")) is int and state["mc_diag_valid"] == 1
        and state.get("mc_fault_live_mask_available") is True
        and state.get("mc_fault_mask_scope") == "live_and_occurred"
        and type(state.get("mc_age_ms")) is int
        and 0 <= state["mc_age_ms"] < 300
        and type(state.get("mc_live_reply_sequence")) is int
        and 0 <= state["mc_live_reply_sequence"] <= 255
        and type(state.get("bp_seq")) is int
        and state["mc_live_reply_sequence"] == state["bp_seq"]
        and all(type(x) is int and 0 <= x <= 65535 for x in masks)
        and state.get("mc_confirmed_algorithm") in ("V/f", "FOC")
        and type(code) is int
        and code in (0, 2, 3, 5)
        and state.get("mc_fault_reason") == {0: 0, 2: 16, 3: 4, 5: 8}[code]
        and (code != 5 or any(masks))
        and (code != 0 or not any(masks))
    ):
        return "missing or inconsistent live MCSDK diagnostic"
    if code == 2:
        return "UART_LINK_LATCH"
    if code == 3:
        return "ESTOP"
    return None


def live_diagnostic_ok(state):
    return diagnostic_blocker(state) is None


def passive_frame_progress(before, after):
    """Uno's uint16 good counter saturates. A changed validated sequence still proves progress."""
    for row in (before, after):
        require(type(row.get("mc_good")) is int and 0 <= row["mc_good"] <= 65535,
                "invalid good-frame counter")
        seq = row.get("mc_live_reply_sequence")
        require(type(seq) is int and 0 <= seq <= 255 and
                all(type(row.get(k)) is int and row[k] == seq for k in ("mc_seq", "bp_seq")),
                "inconsistent frame identity")
        require(all(type(row.get(k)) is int and 0 <= row[k] < 300
                    for k in ("mc_age_ms","bp_age_ms","mc_rsp_age_ms","bp_rsp_age_ms")),
                "stale frame")
    delta = after["mc_good"] - before["mc_good"]
    require(delta >= 0, "counter reset")
    if after["mc_good"] < 65535:
        require(delta > 0, "no new frame")
        return delta
    require(delta > 0 or before["mc_seq"] != after["mc_seq"], "no progress at saturation")
    return None  # The exact count is unknowable across a saturated interval.


def verify_tick_interval(first, last):
    """Bound a 1 kHz HAL tick change by the two host SWD read intervals."""
    for row in (first, last):
        require(type(row.get("tick")) is int and 0 <= row["tick"] < 2**32, "uwTick")
        require(0 <= row["read_start_ms"] <= row["read_end_ms"], "SWD interval")
    shortest = last["read_start_ms"] - first["read_end_ms"]
    longest = last["read_end_ms"] - first["read_start_ms"]
    require(0 <= shortest <= longest < 2**31, "SWD sample ordering")
    delta = (last["tick"] - first["tick"]) & 0xFFFFFFFF
    # Allow for local clock skew and millisecond quantization, including wrap.
    margin = 3 + longest * 0.02
    require(
        0 < delta and shortest - margin <= delta <= longest + margin,
        "Nucleo tick discontinuity, recheck boot and DWT",
    )
    return delta
