"""Verify the frozen 1217/1218 ADC event and replay its protection decision on a PC."""
import argparse
import csv
import hashlib
import json
import zipfile
from pathlib import Path

from unicorn import UC_HOOK_CODE

from air56_capture_archive import decode_v_probe
from read_air56_lso_capture import AMP, decode_trip, page_data
from verify_air56_adc_epoch import ADC1, ADC2, fixture
from verify_air56_lso_timing_aspep import DWT, TIM1


PAIR = (2026121217, 2026121218)
BIF = 0x80


def replay(elf, trip, comparison, rank1, timer_sr, hardware_outputs_off):
    link = fixture(elf, PAIR)
    fw, symbols = link.fw, link.s
    pwm = symbols["PWM_Handle_M1"]

    def switch_on(cpu, address, size, user_data):
        fw.put(TIM1 + 0x44, fw.get(TIM1 + 0x44) | 0x8000)
        link.stub(cpu, address, size, "Register fixture")

    entry = symbols["R3_2_SwitchOnPWM"] & ~1
    fw.cpu.hook_add(UC_HOOK_CODE, switch_on, begin=entry, end=entry)
    fw.put(link.mc + 25, 16, "B")
    fw.call("TSK_MediumFrequencyTaskM1")
    assert fw.get(link.mc + 25, "B") == 4
    fw.put(symbols["air56_long_scalar"], 1, "B")
    fw.put(symbols["air56_vf_millihz"], 16080, "H")
    fw.put(pwm + 0x7a, trip["sampling_sector"] - 1, "B")
    for offset, value in zip((0x88, 0x8c, 0x90, 0xa4), (*trip["offset_counts"], comparison["zero_v"][0])):
        fw.put(pwm + offset, value)
    for adc, initial in zip((ADC1, ADC2), rank1):
        fw.put(adc + 0x80, initial)
        fw.put(adc, 0x40)  # paired JEOS, before the actual handler clears it
    fw.put(ADC2 + 0x84, comparison["v_by_adc"][1])
    fw.put(symbols["air56_current_probe_frame"], 1, "B")
    timer = trip["timer_at_fault_handler"]
    fw.put(TIM1 + 0x10, timer_sr)
    fw.put(TIM1 + 0x24, trip["timer_at_adc_read"]["cnt"])
    fw.put(TIM1 + 0x2c, timer["arr"])
    for i, value in enumerate(timer["ccr"]):
        fw.put(TIM1 + 0x34 + 4*i, value)
    if hardware_outputs_off:
        fw.put(TIM1 + 0x44, fw.get(TIM1 + 0x44) & ~0x8000)
    fw.put(DWT, fw.get(symbols["air56_adc_stamp"]) + 296)
    fw.call("ADC1_2_IRQHandler")
    result = dict(primary=list(rank1), break_flag_injected=bool(timer_sr & BIF),
                  hardware_outputs_off_emulated=hardware_outputs_off,
                  outputs_off=not bool(fw.get(TIM1 + 0x44) & 0x8000),
                  first_fault=fw.get(link.trace + 28))
    if result["first_fault"]:
        frozen = decode_trip(bytes(fw.cpu.mem_read(symbols["air56_trip_record"], 64)),
                             fw.get(link.trace + 12))
        assert frozen["jdr1"] == tuple(rank1) and frozen["phase_counts"] == trip["phase_counts"]
        result["break_flag_in_frozen_trip"] = bool(frozen["timer_at_fault_handler"]["sr"] & BIF)
    return result


def analyze(run, reference):
    capture = run / "capture"
    receipt = json.loads((capture / "archive_receipt.json").read_text())
    bundle = capture / "capture_pages.zip"
    assert receipt["native_confirmed"]
    assert hashlib.sha256(bundle.read_bytes()).hexdigest() == receipt["archive_sha256"]
    epoch = receipt["start_ms"]
    with zipfile.ZipFile(bundle) as z:
        assert z.testzip() is None

        def page(index):
            return page_data(z.read(f"page_{index:03}.bin"), index, epoch & 65535)[1]

        trip = decode_trip(page(257) + page(258), epoch)
        v = decode_v_probe(page(309), epoch)
    assert v["same_frame_overcurrent"] and v["rank1"] == list(trip["jdr1"])
    assert trip["sampling_sector"] == 1 and trip["adc_phases"] == ("V", "W")
    with (capture / "adc_trip_history.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    previous, fault = rows[-2:]
    assert all(row["sector"] == "1" and row["ccr_sample"] == "5184" for row in rows)
    assert [int(fault[key]) for key in ("adc1", "adc2")] == v["rank1"]
    before_codes = [int(previous[key]) / 16 for key in ("adc1", "adc2")]
    fault_codes = [value / 16 for value in trip["jdr1"]]
    deltas = [end - start for start, end in zip(before_codes, fault_codes)]
    earlier = [[int(row[k]) / 16 for row in rows[:-1]] for k in ("adc1", "adc2")]
    previous_max_steps = [max(abs(y-x) for x, y in zip(steps, steps[1:])) for steps in earlier]
    current_v = [(zero - sample) * AMP for zero, sample in zip(v["zero_v"], v["v_by_adc"])]
    adjusted_rank1 = [v["v_by_adc"][1] + v["zero_v"][0] - v["zero_v"][1], trip["jdr1"][1]]
    spacing = (24.5 + 12.5) / 42.5e6
    timer = trip["timer_at_fault_handler"]
    sr = timer["sr"]
    assert sr & BIF and not sr & (0x100 | 0x2000)
    *compare, trigger = timer["ccr"]
    assert max(compare) < trigger

    ref = json.loads((reference / "report.json").read_text(encoding="utf-8"))
    assert not ref["first_overcurrent"]["timer_at_fault_handler"]["sr"] & BIF
    params = json.loads((run.parent / "AIR56B2_profile.json").read_text())["motor"]
    lm = 1.5 * params["Lms"]
    transient_inductance = params["Lls"] + lm - lm**2 / (params["Llr"] + lm)
    delta_v_A = abs(current_v[1] - current_v[0])

    elf = run.parent / "image/ACIM-AIR56B2-LSO_FOC.elf"
    assert hashlib.sha256(elf.read_bytes()).hexdigest() == json.loads(
        (run.parent / "verification.json").read_text())["images_sha256"][elf.name]
    replay_original = replay(elf, trip, v, trip["jdr1"], sr, True)
    replay_no_break = replay(elf, trip, v, trip["jdr1"], sr & ~BIF, False)
    replay_adjusted = replay(elf, trip, v, adjusted_rank1, sr & ~BIF, False)
    assert replay_original["outputs_off"] and replay_original["first_fault"] == 64
    assert replay_original["break_flag_in_frozen_trip"]
    assert replay_no_break["outputs_off"] and replay_no_break["first_fault"] == 64
    assert not replay_no_break["break_flag_in_frozen_trip"]
    assert not replay_adjusted["outputs_off"] and not replay_adjusted["first_fault"]

    return dict(
        capture_sha256=receipt["archive_sha256"], timer_status=f"0x{sr:04X}",
        reference_trip_timer_status=f"0x{ref['first_overcurrent']['timer_at_fault_handler']['sr']:04X}",
        nameplate_model_only=True, prior_codes_adc12=before_codes, first_rank_adc12=fault_codes,
        change_adc12=deltas, prior_max_abs_step_adc12=previous_max_steps,
        common_step_equivalent_input_mV=sum(deltas)/2 * 3300/4096,
        equivalent_fixed_input_reference_drop_mV=3300 * (1-sum(before_codes)/sum(fault_codes)),
        v_current_first_repeat_A=current_v, rank_spacing_us=1e6*spacing,
        compare_margin_before_us=(trigger-max(compare))/170,
        compare_margin_after_us=(2*timer["arr"]-trigger-max(compare))/170,
        simultaneous_break_flag_observed=True, break_order_relative_to_ADC_unknown=True,
        estimated_transient_inductance_H=transient_inductance,
        estimated_winding_voltage_to_change_V=transient_inductance*delta_v_A/spacing,
        effective_inductance_at_325V_mH=1000*325*spacing/delta_v_A,
        fault_u_reconstructed_A=trip["phase_nominal_A"][0],
        capture_interval_us=(int(fault["cycles"])-int(previous["cycles"]))/170,
        replay_as_recorded=replay_original, replay_primary_without_break=replay_no_break,
        analytical_counterfactual_without_break=replay_adjusted,
        hardware_commands=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = analyze(args.run, args.reference)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2)
        file.write("\n")
    print(json.dumps(result))
