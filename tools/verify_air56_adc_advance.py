"""Verify the earlier V/f sample against the unchanged duty plan."""
import json
import math
from copy import deepcopy

import audit_air56_v_adc_window as trip_audit
import verify_air56_break_adc_timeline as timeline
import verify_air56_break_dma_entry as break_entry
import verify_air56_off_dwt_schedule as off
from prepare_air56_adc_advance import ADVANCE_TICKS, BASE, OUT, PAIR
from prepare_air56_scalar_ramp50 import ROOT, digest
from verify_air56_lso_adc_window import PHASE_PAIRS
from verify_air56_lso_timing_aspep import Firmware, TIM1
from verify_air56_vf_reference import archived_peak

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"
RUN = BASE / "vf_break_dma_50hz_20261213_222808_772069"
ARR, DEFAULT_TRIGGER, SETTLE, ACQ = 5312, 5184, 771, 184
EARLY_TRIGGER = DEFAULT_TRIGGER - ADVANCE_TICKS
REGULAR_START = ARR + 256
PAIRED_TICKS_WITH_LATENCY = 306
CARRIER_HZ, AUTO_STOP_MS = 16000, 22000


def firmware(elf):
    fw = Firmware(elf)
    fw.put(TIM1 + 0x2C, ARR)
    fw.put(fw.sym["air56_scalar_bias"], 1, "B")
    return fw


def duty_plan(fw, command):
    pwm = fw.sym["PWM_Handle_M1"]
    assert fw.call("PWMC_SetPhaseVoltage", pwm, command) == 0
    return fw.words(TIM1 + 0x34, 4), fw.get(pwm + 122, "B")


def empty_stats():
    return dict(frames=0, advanced=0, paired_at_original_strobe=0, single_rank_unchanged=0,
                min_advanced_settle_ticks=None, min_advanced_next_edge_ticks=None)


def compare_plan(before, after, magnitude, angle, stats):
    command = before.call("MCM_Rev_Park_Generic", magnitude << 16, angle)
    old, pair_old = duty_plan(before, command)
    new, pair_new = duty_plan(after, command)
    assert new[:3] == old[:3] and pair_old == pair_new, (old, new, angle)
    duties, trigger = new[:3], new[3]
    largest = max(duties)
    can_advance = old[3] == DEFAULT_TRIGGER and EARLY_TRIGGER > largest + SETTLE
    assert trigger == (EARLY_TRIGGER if can_advance else old[3]), (magnitude, angle, old, new)
    assert 0 < trigger <= DEFAULT_TRIGGER
    assert all(duties[p] + SETTLE < trigger for p in PHASE_PAIRS[pair_new])
    assert all(c + SETTLE < trigger or c > trigger + ACQ for c in duties)
    stats["frames"] += 1
    if can_advance:
        margin = trigger - largest
        trailing = 2 * ARR - largest - trigger - PAIRED_TICKS_WITH_LATENCY
        assert margin > SETTLE and trailing > 0 and trigger + PAIRED_TICKS_WITH_LATENCY < REGULAR_START
        stats["advanced"] += 1
        old_margin = stats["min_advanced_settle_ticks"]
        stats["min_advanced_settle_ticks"] = margin if old_margin is None else min(old_margin, margin)
        old_trailing = stats["min_advanced_next_edge_ticks"]
        stats["min_advanced_next_edge_ticks"] = trailing if old_trailing is None else min(old_trailing, trailing)
    elif trigger == DEFAULT_TRIGGER and trigger > largest + SETTLE:
        stats["paired_at_original_strobe"] += 1
    else:
        stats["single_rank_unchanged"] += 1


def window_sweep():
    before = firmware(BASE / "image" / ELF.name)
    after = firmware(ELF)
    grid = empty_stats()
    for magnitude in range(0, 25886, 512):
        for angle in range(0, 65536, 256):
            compare_plan(before, after, magnitude, angle, grid)
    maximum = empty_stats()
    for angle in range(65536):
        compare_plan(before, after, 25886, angle, maximum)

    phase = 0
    bus = 323
    per_band = [empty_stats() for _ in range(5)]
    for carrier in range(AUTO_STOP_MS * CARRIER_HZ // 1000):
        if carrier % 32 == 0:
            mhz = min(50000, carrier // 32 * 5)
            increment = mhz * 67109 // 250
            magnitude = min(25886, int(archived_peak(mhz) * math.sqrt(3) * 32767 / bus))
        phase = (phase + increment) & 0xFFFFFFFF
        compare_plan(before, after, magnitude, phase >> 16, per_band[min(mhz // 10000, 4)])
    stats = dict(carriers=sum(band["frames"] for band in per_band), bus_V=bus, model_based=True,
                 frequency_bands=[dict(min_hz=i * 10, max_hz=(i + 1) * 10, **band)
                                  for i, band in enumerate(per_band)],
                 angle_grid=grid, all_angles_at_modulation_cap=maximum,
                 regular_adc_margin_ticks=REGULAR_START - EARLY_TRIGGER - PAIRED_TICKS_WITH_LATENCY,
                 phase_duties_and_pairs_equal=True)
    assert stats["carriers"] == 352000 and per_band[1]["advanced"] > 0
    assert maximum["paired_at_original_strobe"] > 0 and maximum["single_rank_unchanged"] > 0
    # Short V/f and FOC both use the same path with the long-scalar flag clear.
    before.put(before.sym["air56_scalar_bias"], 0, "B")
    after.put(after.sym["air56_scalar_bias"], 0, "B")
    for angle in range(0, 65536, 256):
        command = before.call("MCM_Rev_Park_Generic", 4000 << 16, angle)
        assert duty_plan(before, command) == duty_plan(after, command)
    return stats


def captured_frame():
    _, recorded, captured, v, _ = trip_audit.read_capture(RUN)
    trip = deepcopy(recorded)
    fw = firmware(ELF)
    pwm = fw.sym["PWM_Handle_M1"]
    duty_u, duty_v, duty_w, original = trip["timer_at_fault_handler"]["ccr"]
    for index, duty in enumerate((duty_u, duty_v, duty_w)):
        fw.put(pwm + 80 + 2 * index, duty, "H")
    assert fw.call("R3_2_SetADCSampPointSectX", pwm) == 0
    duties = fw.words(TIM1 + 0x34, 4)
    assert duties == (duty_u, duty_v, duty_w, original - ADVANCE_TICKS)
    trip["timer_at_fault_handler"]["ccr"] = duties
    last = captured["last_adc"].copy()
    last["trgo_tick"] -= ADVANCE_TICKS
    last["observation_end_tick"] -= ADVANCE_TICKS
    trip["timer_at_adc_read"]["cnt"] += ADVANCE_TICKS
    replay = trip_audit.replay(trip, v["zero_v"], last["rank1"]["jdr"], last["rank2"]["jdr"], last)
    assert replay["first_fault"] == 64 and not replay["moe_after"]
    assert replay["phase_counts"] == recorded["phase_counts"]
    return dict(original_trigger=original, advanced_trigger=duties[3], measured_phase_compares=list(duties[:3]),
                actual_adc_codes_replayed=replay, analog_effect_of_shift_measured=False)


def main():
    timeline.ELF, timeline.PAIR = ELF, PAIR
    captured = captured_frame()
    break_entry.archive_regression()
    windows = window_sweep()
    print(json.dumps({"ramp_carriers_checked": windows["carriers"], "grid_cases": windows["angle_grid"]["frames"],
                      "max_modulation_cases": windows["all_angles_at_modulation_cap"]["frames"]}), flush=True)

    off.BASE, off.OUT, off.PAIR, off.ELF = BASE, OUT, PAIR, ELF
    off.main()
    path = OUT / "preserved_inputs_sha256.json"
    preserved = json.loads(path.read_text())
    for folder in (RUN, BASE / "hardware_install_r2"):
        for file in folder.rglob("*"):
            if file.is_file():
                preserved[file.relative_to(ROOT).as_posix()] = digest(file)
    assert all(digest(ROOT / name) == expected for name, expected in preserved.items())
    path.write_text(json.dumps(preserved, indent=2) + "\n")
    report_path = OUT / "verification.json"
    report = json.loads(report_path.read_text())
    report.update(adc_advance_ticks=ADVANCE_TICKS, windows=windows, captured_frame=captured,
                  archive_defers_ack_for_page_314=True, protections_unchanged=True, preserved_files=len(preserved))
    report_path.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
