"""Verify the frozen ADC pre-trigger history through the compiled IRQ and UART paths."""
import csv
import json
import tempfile
from pathlib import Path

import verify_air56_capture_ack as archive
import verify_air56_lso_adc_window as adc
from prepare_air56_trip_history import BASE, OUT, PAIR
from read_air56_lso_capture import AMP, decode_trip, download_pages
from verify_air56_adc_zero import polarize
from verify_air56_lease_stack import nested
from verify_air56_lso_timing_aspep import Firmware, test_ccm_startup

ELF = OUT / "image" / archive.ELF.name
BENCH = BASE / "vf_once_20261201_160950_149371"


def replay_bench_trip(*, effective_v_offset=False):
    trip = json.loads((BENCH / "analysis.json").read_text())["trip"]
    adc.startup.NEW = PAIR
    link, _, _ = adc.startup.startup_fixture(ELF, algorithm=1, caps=3)
    fw, s = link.fw, link.s
    pwm = s["PWM_Handle_M1"]
    fw.cpu.mem_map(0x50000000, 0x1000)
    fw.put(s["pwmcHandle"], pwm)
    fw.put(pwm + 0x7a, trip["sampling_sector"] - 1, "B")
    for offset, value in zip((0x88, 0x8c, 0x90), trip["offset_counts"]):
        fw.put(pwm + offset, value)
    offsets = trip["offset_counts"].copy()
    if trip["sampling_sector"] in (1, 6):
        adc1_v_offset = trip["jdr1"][0] + trip["phase_counts"][1]
        fw.put(pwm + 0xa4, adc1_v_offset)
        if effective_v_offset:
            offsets[1] = adc1_v_offset
    for adc_base, raw in zip((0x50000000, 0x50000100), trip["jdr1"]):
        fw.put(adc_base + 0x80, raw)
        fw.put(adc_base, 0x40)
    fw.put(adc.TIM1, trip["timer_at_adc_read"]["cr1"])
    fw.put(adc.TIM1 + 0x24, trip["timer_at_adc_read"]["cnt"])
    fw.put(adc.TIM1 + 0x2c, trip["timer_at_fault_handler"]["arr"])
    for i, value in enumerate(trip["timer_at_fault_handler"]["ccr"]):
        fw.put(adc.TIM1 + 0x34 + 4*i, value)
    fw.call("ADC1_2_IRQHandler")
    assert not fw.get(adc.TIM1 + 0x44) & 0x8000 and fw.get(link.trace + 28) == 64
    event = decode_trip(bytes(fw.cpu.mem_read(s["air56_trip_record"], 64)), fw.get(link.trace + 12))
    assert event["sampling_sector"] == trip["sampling_sector"]
    assert list(event["offset_counts"]) == offsets
    for key in ("jdr1", "phase_counts"):
        assert list(event[key]) == trip[key]
    return dict(raw=event["jdr1"], phase_counts=event["phase_counts"], fault=64, outputs_off=True)


def check_history(trip_at, ramp):
    results = {}
    def currents(tick):
        scale = min(1., tick / trip_at) if ramp else float(tick >= trip_at)
        # Exactly representable in the 12-bit ADC; reconstructed V trips.
        return tuple(v * scale * AMP for v in (-1968, 2288, -320))

    def feedback(fw, pwm):
        zero = polarize(fw, pwm)
        # The plant normally refreshes HAL every two ms. Model the free-running
        # DWT independently so it never rewinds on the intermediate millisecond.
        origin = fw.get(fw.sym["uwTick"]) * 170000
        ticks = 0
        def clock(cpu, address, size, data):
            nonlocal ticks
            ticks += 1
            fw.put(adc.DWT, (origin + ticks * 10625) & 0xffffffff)
        irq = fw.sym["ADC1_2_IRQHandler"] & ~1
        fw.cpu.hook_add(adc.UC_HOOK_CODE, clock, begin=irq, end=irq)
        return zero

    def inspect(link):
        # The plant fixture skips foreground UART polling while stepping the IRQ.
        link.fw.put(link.s["air56_uart_poll_cycles"], link.now * 170000)
        def rpc(path, body=None):
            if body is None:
                frames = link.send()
                return dict(fw_build=PAIR[0], mc_fw_build=PAIR[1], state="SAFE", pwm=0,
                            bp_status=frames[0][3], mc_age_ms=0, mc_lso_page_hex=frames[2].hex())
            _, op, value = body["cmd"].split()
            archive.cfg(link, 7 if op == "PAGE" else 8, int(value, 10 if op == "PAGE" else 16))
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            download_pages(rpc, dest)
            with (dest / "adc_trip_history.csv").open() as stream:
                rows = list(csv.DictReader(stream))
            receipt = json.loads((dest / "archive_receipt.json").read_text())
            assert receipt["native_confirmed"]
            last = int(rows[-1]["sequence"])
            assert len(rows) == min(last, 16)
            for row in rows:
                tick = int(row["sequence"])
                expected = currents(tick)
                for label, value in zip(("iu_A", "iv_A", "iw_A"), expected):
                    assert abs(float(row[label]) - value) <= 16.1 * AMP, (tick, label)
            results.update(records=len(rows), first=int(rows[0]["sequence"]), last=last,
                           adc1=[int(row["adc1"]) for row in rows], receipt=receipt)

    adc.startup.NEW = PAIR
    result = adc.model_from_timer(ELF, OUT, duration_ms=10, algorithm=1, caps=3,
        use_adc_irq=True, expected_fault=64, expect_run=False, sample_currents=currents,
        prepare_feedback=feedback, output=inspect)
    assert results["last"] == round(result["stop_ms"] * 16)
    return results


if __name__ == "__main__":
    report = {"recorded_trip": replay_bench_trip()}
    for label, tick, ramp in (("first_sample", 1, False), ("one_sample_spike", 49, False),
                              ("growing_current", 80, True)):
        report[label] = check_history(tick, ramp)
    assert report["first_sample"]["records"] == 1
    assert report["one_sample_spike"]["first"] == 34
    assert len(set(report["growing_current"]["adc1"])) > 4
    archive.ELF, archive.PAIR = ELF, PAIR
    archive.test_busy(False)
    archive.test_busy(True)
    with tempfile.TemporaryDirectory() as folder:
        report["resume_archive"] = archive.test_archive(Path(folder))
    report["ccm_code_bytes"] = test_ccm_startup(ELF)
    report["nested"] = nested(OUT, PAIR)
    assert report["nested"]["margin"] > 0 and not report["nested"]["tick_stores"]
    steps, lso = Firmware(ELF).off_dwt_fixture()
    assert len(steps) == len(lso) == 64
    report.update(emulated_cases=len(steps), emulated_max_instructions=max(steps),
                  physical_DWT_measured=False, hardware_commands=0)
    (OUT / "verification.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
