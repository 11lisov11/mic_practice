"""Reproduce the captured V trip and check timing and winding-current plausibility."""
import argparse
import csv
import json
import zipfile
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ

import verify_air56_break_adc_timeline as fixture
from air56_break_adc_timeline import HOLD_FROM_RANK_START, PAGES, RANK_PERIOD, TIM2_HZ, decode_timeline, delta
from air56_capture_archive import decode_v_probe
from prepare_air56_break_dma_entry import OUT, PAIR
from prepare_air56_scalar_ramp50 import ROOT, digest
from read_air56_lso_capture import AMP, decode, decode_trip, page_data
from verify_air56_adc_epoch import ADC1, ADC2, TIM_IRQ
from verify_air56_regular_adc_slot import regular_case
from verify_air56_lso_timing_aspep import DWT, TIM1

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"
TIM1_SR = TIM1 + 0x10
TIM1_BDTR = TIM1 + 0x44
ADC_UNITS = (ADC1, ADC2)


def read_capture(run):
    capture = run / "capture"
    receipt = json.loads((capture / "archive_receipt.json").read_text())
    bundle = capture / "capture_pages.zip"
    epoch = receipt["start_ms"]
    assert receipt["native_confirmed"] and digest(bundle) == receipt["archive_sha256"]
    with zipfile.ZipFile(bundle) as archive:
        assert archive.testzip() is None

        def page(index):
            return page_data(archive.read(f"page_{index:03}.bin"), index, epoch & 65535)[1]

        trip = decode_trip(page(257) + page(258), epoch)
        timing = decode_timeline({index: page(index) for index in PAGES}, epoch, require_break_entry=True)
        v = decode_v_probe(page(309), epoch)
        trace, _ = decode(archive.read("capture.bin"))
    assert trace["first_fault"] == 64 and trip["phase_threshold_crossings"] == ["V"]
    assert trip["sampling_sector"] == v["sector"] == timing["last_adc"]["sector"] == 5
    assert tuple(timing["last_adc"]["rank1"]["jdr"]) == trip["jdr1"]
    assert timing["last_adc"]["overcurrent"] and not timing["last_adc"]["bif_observed"]
    # Page 309 refreshed after the trip. Only its stable offsets belong here.
    # Page 312 retains both ranks of the actual trip frame.
    assert v["cycles"] > trip["cycles_since_start"] and v["zero_v"][1] == trip["offset_counts"][1]
    with (capture / "adc_trip_history.csv").open(newline="", encoding="utf-8") as file:
        history = list(csv.DictReader(file))
    assert all(row["sector"] == "5" for row in history)
    assert tuple(int(history[-1][f"adc{i}"]) for i in (1, 2)) == trip["jdr1"]
    assert [int(history[-2][f"adc{i}"]) for i in (1, 2)] == timing["previous_adc"]["rank1"]["jdr"]
    return bundle, trip, timing, v, history


def microseconds(ticks):
    return ticks * 1e6 / TIM2_HZ


def pwm_window(trip, timing):
    top = trip["timer_at_fault_handler"]["arr"]
    u, v, w, trigger = trip["timer_at_fault_handler"]["ccr"]
    last_phase_compare = max(u, v, w)
    last = timing["last_adc"]
    last_trigger = last["trgo_tick"]
    assert trip["timer_at_adc_read"]["counting_down"]
    assert (top, trigger) == (5312, 5184)
    assert delta(last["rank1"]["nominal_hold_tick"], last_trigger) == HOLD_FROM_RANK_START
    assert delta(last["rank2"]["nominal_hold_tick"], last_trigger) == HOLD_FROM_RANK_START + RANK_PERIOD
    assert delta(last_trigger, timing["previous_adc"]["trgo_tick"]) == 2 * top
    # The asynchronous trigger path can add up to 2.5 ADC clocks.
    # At PLL ADC clock 42.5 MHz this is 10 ticks of the 170 MHz timer.
    conversion_end = trigger + 2 * RANK_PERIOD + 10
    earliest_next_compare = 2 * top - last_phase_compare
    earliest_regular = top + 256  # Actual guard in regular_conversion_manager.c.
    assert conversion_end < earliest_next_compare and conversion_end < earliest_regular
    assert trip["timer_at_adc_read"]["cnt"] > last_phase_compare
    return dict(arr=top, ccr_uvws=[u, v, w, trigger],
                pwm_period_us=microseconds(2 * top),
                last_compare_to_trigger_us=microseconds(trigger - last_phase_compare),
                last_compare_to_trigger_minus_configured_deadtime_us=microseconds(trigger - last_phase_compare) - 1.35,
                conversion_end_to_next_compare_us=microseconds(earliest_next_compare - conversion_end),
                conversion_end_to_earliest_regular_start_us=microseconds(earliest_regular - conversion_end),
                apex_after_trigger_us=microseconds(top - trigger),
                nominal_hold_after_trigger_us=[microseconds(HOLD_FROM_RANK_START),
                                               microseconds(HOLD_FROM_RANK_START + RANK_PERIOD)],
                cnt_at_cpu_adc_read=trip["timer_at_adc_read"]["cnt"],
                downcount_at_adc_read=True, expected_pwm_state_in_both_apertures="all low sides on",
                guard_checked_in_compiled_code=True)


def queue(link, trip, *, near_edge=False):
    fw, s = link.fw, link.s
    pwm = s["PWM_Handle_M1"]
    arr = trip["timer_at_fault_handler"]["arr"]
    u, v, w, trigger = trip["timer_at_fault_handler"]["ccr"]
    if near_edge:
        w = trigger - 771  # Equality at the configured settling boundary must reject the repeat.
    fw.put(TIM1 + 0x2C, arr)
    for channel, compare in enumerate((u, v, w, trigger)):
        fw.put(TIM1 + 0x34 + 4 * channel, compare)
    fw.put(pwm + 0x7A, trip["sampling_sector"] - 1, "B")
    fw.put(s["air56_current_probe_requested"], 1, "B")
    for adc in ADC_UNITS:
        fw.put(adc, 0)
        fw.put(adc + 0x4C, 0)
    fw.call(TIM_IRQ)
    contexts = [fw.get(adc + 0x4C) for adc in ADC_UNITS]
    assert all(contexts) and [word & 3 for word in contexts] == [int(not near_edge)] * 2
    assert bool(fw.get(s["air56_current_probe_frame"], "B")) != near_edge
    assert [word >> 9 & 31 for word in contexts] == [1, 7]  # U on ADC1, V on ADC2.
    assert all((word >> 7 & 3) == 1 for word in contexts)
    if not near_edge:
        assert [word >> 15 & 31 for word in contexts] == [7, 6]  # V on ADC1, W on ADC2.
    assert fw.get(TIM1 + 4) >> 4 & 7 == 7  # TRGO = OC4REF.
    return contexts


def replay(trip, v_offsets, primary, duplicate, adc_frame):
    link = fixture.start_capture()
    fw, s = link.fw, link.s
    pwm = s["PWM_Handle_M1"]
    # Restore rising-edge context just as a preceding update would.
    for adc in ADC_UNITS:
        fw.put(adc, 0)
    fw.call(TIM_IRQ)
    for offset, value in zip((0x88, 0x8C, 0x90, 0xA4), (*trip["offset_counts"], v_offsets[0])):
        fw.put(pwm + offset, value)
    fw.put(s["air56_vf_millihz"], 11510, "H")
    contexts = queue(link, trip)
    fw.put(TIM1_SR, trip["timer_at_fault_handler"]["sr"])
    fw.put(TIM1 + 0x24, trip["timer_at_adc_read"]["cnt"])
    fw.put(TIM1, trip["timer_at_adc_read"]["cr1"])
    fw.put(fixture.TIM2_SR, 2)
    fw.put(fixture.TIM2_CCR1, adc_frame["trgo_tick"])
    fw.put(fixture.TIM2_CNT, adc_frame["observation_end_tick"])
    for adc, rank1, rank2 in zip(ADC_UNITS, primary, duplicate):
        fw.put(adc + 0x4C, 0)
        fw.put(adc + 0x80, rank1)
        fw.put(adc + 0x84, rank2)
        fw.put(adc, 0x40)
    read_order = []

    def watch(cpu, access, addr, size, value, user_data):
        read_order.append(dict(address=hex(addr), moe=bool(fw.get(TIM1_BDTR) & fixture.MOE)))

    for adc in ADC_UNITS:
        for offset in (0x80, 0x84):
            address = adc + offset
            fw.cpu.hook_add(UC_HOOK_MEM_READ, watch, begin=address, end=address)
    fw.put(DWT, fw.get(s["air56_adc_stamp"]) + 529)
    fw.call("ADC1_2_IRQHandler")
    fault = fw.get(link.trace + 28)
    assert not fw.get(s["air56_timeline_break_seen"], "B")
    saved_counts = None
    if fault:
        raw = bytes(fw.cpu.mem_read(s["air56_trip_record"], 64))
        saved = decode_trip(raw, fw.get(link.trace + 12))
        assert saved["jdr1"] == tuple(primary) and not saved["timer_at_fault_handler"]["sr"] & fixture.BIF
        saved_counts = saved["phase_counts"]
    return dict(jsqr=[hex(word) for word in contexts], first_fault=fault, phase_counts=saved_counts,
                moe_after=bool(fw.get(TIM1_BDTR) & fixture.MOE), register_reads=read_order)


def audit(run):
    bundle, trip, timing, v, history = read_capture(run)
    archive_hash = digest(bundle)
    approved = json.loads((OUT / "verification.json").read_text())
    installed = json.loads((OUT / "hardware_install_r2/report.json").read_text())
    assert digest(ELF) == approved["images_sha256"][ELF.name]
    assert digest(ELF.with_suffix(".bin")) == installed["nucleo_hex_readback_sha256"]
    assert approved["current_limit_A"] == 1.35 and tuple(installed["pair"]) == PAIR
    fixture.ELF, fixture.PAIR = ELF, PAIR
    last, prior = timing["last_adc"], timing["previous_adc"]
    v_zero_first, v_zero_second = reversed(v["zero_v"])
    first, repeat = last["rank1"]["jdr"], last["rank2"]["jdr"]
    # Quantize both counterfactuals to the closest left-aligned 12-bit code.
    normalized_primary_v = round((repeat[0] + v_zero_first - v_zero_second) / 16) * 16
    normalized_repeat_v = round((first[1] + v_zero_second - v_zero_first) / 16) * 16
    nominal_first = [first[0], normalized_primary_v]
    cases = {
        "actual": replay(trip, v["zero_v"], first, repeat, last),
        "previous": replay(trip, v["zero_v"], prior["rank1"]["jdr"], prior["rank2"]["jdr"], prior),
        "v_primary_counterfactual": replay(trip, v["zero_v"], nominal_first, repeat, last),
        "v_repeat_only_counterfactual": replay(trip, v["zero_v"], nominal_first,
                                               [normalized_repeat_v, repeat[1]], last),
    }
    assert cases["actual"]["first_fault"] == 64 and not cases["actual"]["moe_after"]
    assert cases["actual"]["phase_counts"] == trip["phase_counts"]
    assert all(not case["first_fault"] and case["moe_after"] for key, case in cases.items() if key != "actual")
    repeat_addresses = {hex(adc + 0x84) for adc in ADC_UNITS}
    repeat_reads = [row for row in cases["actual"]["register_reads"] if row["address"] in repeat_addresses]
    assert {row["address"] for row in repeat_reads} == repeat_addresses and not any(row["moe"] for row in repeat_reads)
    reject_link = fixture.start_capture()
    for adc in ADC_UNITS:
        reject_link.fw.put(adc, 0)
    reject_link.fw.call(TIM_IRQ)
    falling_back = queue(reject_link, trip, near_edge=True)

    geometry = pwm_window(trip, timing)
    regular_result, regular_starts, _ = regular_case(ELF, entered=5054, first_trigger=5184)
    assert regular_result == 51040 and len(regular_starts) == 1
    assert regular_starts[0][1] > 5184 + 2 * RANK_PERIOD + 10 and regular_starts[0][2:] == (0, 0)
    geometry["regular_start_phase_in_pc_fixture"] = regular_starts[0][1]
    geometry["near_edge_falls_back_to_one_rank_jsqr"] = [hex(word) for word in falling_back]

    v_first_A = (v_zero_first - first[1]) * AMP
    v_repeat_A = (v_zero_second - repeat[0]) * AMP
    d_current = abs(v_first_A - v_repeat_A)
    duration = RANK_PERIOD / TIM2_HZ
    cpu_interval = int(history[-1]["cycles"]) - int(history[-2]["cycles"])
    adc_interval = delta(last["trgo_tick"], prior["trgo_tick"])
    bus = json.loads((run / "after.json").read_text())["bp_vdc"]
    m = json.loads((OUT / "AIR56B2_profile.json").read_text())["motor"]
    lm = 1.5 * m["Lms"]
    inductance = m["Lls"] + lm - lm**2 / (m["Llr"] + lm)
    adc2_previous_w = prior["rank2"]["jdr"][1]
    assert adc2_previous_w > nominal_first[1] > first[1]
    earlier = [int(row["adc2"]) for row in history[:-1]]
    pure_reference_prediction = prior["rank1"]["jdr"][1] * first[0] / prior["rank1"]["jdr"][0]
    expected_gap = ((v_zero_first - first[1]) - (v_zero_second - repeat[0])) / 16
    previous_files = json.loads((OUT / "preserved_inputs_sha256.json").read_text())
    assert all(digest(ROOT / path) == expected for path, expected in previous_files.items())
    assert digest(bundle) == archive_hash
    return dict(
        capture_sha256=archive_hash, current_limit_A=approved["current_limit_A"], hardware_commands=0,
        old_files_verified=len(previous_files), timing=geometry, installed_elf_sha256=digest(ELF),
        v_first_and_repeat_A=[v_first_A, v_repeat_A], v_delta_A=d_current,
        sample_gap_us=microseconds(RANK_PERIOD), cpu_observation_interval_us=microseconds(cpu_interval),
        hardware_trigger_interval_us=microseconds(adc_interval), v_delta_lsb12=expected_gap,
        v_input_voltage_disagreement_mV=expected_gap * 3300 / 4096,
        recorded_primary_step_lsb12=[(x-y)/16 for x, y in zip(first, prior["rank1"]["jdr"])],
        prior_max_v_step_lsb12=max(abs(a-b) for a, b in zip(earlier, earlier[1:])) / 16,
        v_residual_after_uniform_reference_change_fit_lsb12=(first[1]-pure_reference_prediction)/16,
        simple_passive_adc2_previous_w_settling_would_move_v_code_up=True,
        physical_model=dict(profile_estimated=True, bus_V=bus, transient_inductance_H=inductance,
                            stator_leakage_H=m["Lls"], required_di_dt_A_per_us=d_current / duration / 1e6,
                            required_inductive_V=inductance*d_current/duration,
                            required_V_with_only_stator_leakage=m["Lls"]*d_current/duration,
                            assumed_full_bus_max_delta_A=bus*duration/inductance,
                            equivalent_inductance_at_full_bus_H=bus*duration/d_current),
        pc_replay=cases, observed_hw_break=False,
        likely_mechanism="measurement transient rather than a winding-current step",
        exact_analog_origin_identified=False,
        notes=["Calculated timer edges are PWM commands, not measured switching-node voltage.",
               "The two ADCs see the same V input at different aperture times.",
               "The previous W residue in a passive ADC sample capacitor has the opposite sign.",
               "Exact cause needs an independent analog reference. No current limit or firmware was changed."],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.run)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2)
        file.write("\n")
    print(json.dumps({key: value for key, value in result.items() if key not in ("pc_replay", "notes")}))
