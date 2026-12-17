"""Reconcile the short isolated Saleae test and the separate powered 1224 trip offline."""

import csv
import hashlib
import json
import math
import statistics
import struct
import zipfile
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_SP

from air56_break_adc_timeline import decode_timeline, delta
from air56_capture_archive import decode_v_probe
from read_air56_lso_capture import AMP, page_data
from verify_air56_adc_advance import ARR, ELF, OUT, duty_plan, firmware
from verify_air56_vf_reference import archived_peak
from verify_air56_lso_timing_aspep import DWT, TIM1


def classify(saved, result, cfsr, hfsr):
    if cfsr or hfsr:
        return "cpu_fault"
    if saved[2] == result[2] or saved[7] == result[7]:
        return "stale_or_incomplete"
    if result[0] != 0x50574D31 or result[8] != 0x454E4431:
        return "bad_markers"
    if result[3] != 0x02393C72 or result[5] != result[3] or result[6] & 0x180:
        return "protection_or_timer"
    if result[1] != 5:
        return "early_exit"
    return "completed"


def snapshot(folder):
    result = json.loads((folder / "result_words.json").read_text())
    saved = struct.unpack_from(
        f"<{len(result)}I", (folder / "preserved_main_ram.bin").read_bytes(), 0x5400
    )
    cfsr, hfsr, _, _, bfar, _ = json.loads(
        (folder / "fault_registers.json").read_text()
    )
    return dict(
        status=classify(saved, result, cfsr, hfsr),
        unchanged=list(saved) == result,
        cfsr=hex(cfsr),
        hfsr=hex(hfsr),
        bfar=hex(bfar) if cfsr & 0x8000 else None,
    )


def emulate(folder, event):
    """Execute the saved diagnostic in Unicorn. Mock inputs and time, no physical I/O."""
    fw = firmware(ELF)
    entry, record, gpio = 0x10001F60, 0x20005400, 0x48000010
    fw.cpu.mem_map(0x48000000, 0x1000)
    fw.cpu.mem_write(0x20000000, (folder / "preserved_main_ram.bin").read_bytes())
    fw.cpu.mem_write(0x10000000, (folder / "preserved_ccm_ram.bin").read_bytes())
    fw.cpu.mem_write(entry, (folder / "ram_capture.bin").read_bytes())
    saved = fw.words(record, 13)
    timer = (
        (folder / "commands.log")
        .read_text()
        .split("read_memory 0x40012c00 32 25")[1]
        .strip()
        .splitlines()[0]
    )
    for i, word in enumerate(timer.split()):
        fw.put(TIM1 + 4 * i, int(word, 16))
    fw.put(DWT - 4, 1)
    fw.put(DWT, 0xFFFFF000)
    fw.put(gpio, 64)
    fw.cpu.reg_write(UC_ARM_REG_SP, 0x20005800)

    def clock(cpu, access, address, size, value, data):
        fw.put(DWT, (fw.get(DWT) + 1700) & 0xFFFFFFFF)
        if fw.get(record + 4) == 3 and fw.get(TIM1 + 0x44) & 0x8000:
            if event == "sd_low":
                fw.put(gpio, 0)
            elif event == "break":
                fw.put(TIM1 + 0x10, 0x80)
                fw.put(TIM1 + 0x44, 0x02393C72)
            elif event == "moe_off":
                fw.put(TIM1 + 0x44, 0x02393C72)

    def finish(cpu, access, address, size, value, data):
        if value == 0x454E4431:
            cpu.emu_stop()

    fw.cpu.hook_add(UC_HOOK_MEM_READ, clock, begin=DWT, end=DWT)
    fw.cpu.hook_add(UC_HOOK_MEM_WRITE, finish, begin=record + 32, end=record + 32)
    fw.cpu.emu_start(entry | 1, 0, count=200000)
    result = fw.words(record, 13)
    assert not fw.get(TIM1 + 0x44) & 0x8000
    assert result[1] == (5 if event == "ok" else 3)
    assert result[8] == 0x454E4431 and result[2] != saved[2] and result[7] != saved[7]
    if event == "ok":
        assert classify(saved, result, 0, 0) == "completed"
        assert classify(result, result, 0, 0) == "stale_or_incomplete"
    else:
        assert (result[9] & 64 == 0) == (event == "sd_low")
        assert bool(result[10] & 0x80) == (event == "break")
        assert bool(result[11] & 0x8000) == (event == "sd_low")
    return dict(status=classify(saved, result, 0, 0), stage=result[1], outputs_off=True)


def isolated(folder):
    with (folder / "digital.csv").open(newline="") as stream:
        rows = list(csv.reader(stream))[1:]
    events = [(round(float(t) * 1e9), tuple(map(int, pins))) for t, *pins in rows]
    assert all(pins[6] for _, pins in events)
    widths = []
    for channel in (0, 2, 4):
        on = None
        pulses = []
        for t, pins in events:
            assert not (pins[channel] and pins[channel + 1])
            if pins[channel] and on is None:
                on = t
            elif not pins[channel] and on is not None:
                pulses.append((on, t))
                on = None
        assert on is None and len(pulses) >= 3
        widths.append(pulses)
    assert widths[0] == widths[1] == widths[2]
    pulses = widths[0]
    record = json.loads((folder / "result_words.json").read_text())
    assert record[1] == 3 and record[-1] == 0x454E4431
    assert record[5] == record[3] and not (record[6] & 0x180)
    return dict(
        high_pulses_per_leg=len(pulses),
        all_high_gate_edges_coincident_at_sample_resolution=True,
        first_high_us=(pulses[0][1] - pulses[0][0]) / 1000,
        steady_high_us=statistics.median(end - start for start, end in pulses[1:-1])
        / 1000,
        window_us=(events[-2][0] - pulses[0][0]) / 1000,
        exit_stage=record[1],
        exit_reason_latched=False,
        complete=False,
    )


def load_run(folder):
    receipt = json.loads((folder / "archive_receipt.json").read_text())
    epoch = receipt["start_ms"]
    archive = folder / "capture_pages.zip"
    assert receipt["native_confirmed"]
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == receipt["archive_sha256"]
    with zipfile.ZipFile(archive) as z:
        assert not z.testzip()
        pages = {}
        for name in z.namelist():
            if name.startswith("page_") and name.endswith(".bin"):
                i = int(Path(name).stem.split("_")[1])
                assert i not in pages
                pages[i] = page_data(z.read(name), i, epoch & 65535)[1]
    assert len(pages) == receipt["pages"]
    tl = decode_timeline(pages, epoch, require_break_entry=True)
    probe = decode_v_probe(pages[309], epoch)
    magic, start, _, rows, reason, worst, fault, count = struct.unpack("<8I", pages[0])
    assert (
        magic == 0x324F534C
        and start == epoch
        and rows == 1
        and reason == 4
        and not fault
    )
    peaks = struct.unpack_from("<3H", pages[1], 8)
    last = tl["last_adc"]
    prev = tl["previous_adc"]
    assert last["rank1"]["jdr"] == probe["rank1"] and last["sector"] == probe["sector"]
    assert last["moe_observed"] and prev["moe_observed"] and last["sd_high_observed"]
    assert not last["exti_pending_observed"] and not last["bif_observed"]
    assert tl["break_irq_sd_high"] is False
    ticks = delta(last["trgo_tick"], prev["trgo_tick"])
    assert ticks == 2 * ARR
    assert tl["timer_hz"] == 170_000_000
    elapsed = delta(tl["break_first_irq_tick"], last["trgo_tick"])
    return dict(
        pages_verified=len(pages),
        post_bootstrap_samples=count,
        nominal_span_first_to_last_us=(count - 1) * ticks / 170,
        fast_max_cycles=worst,
        measured_peak_A=[p * AMP for p in peaks],
        last_v_A=[(z - x) * AMP for z, x in zip(probe["zero_v"], probe["v_by_adc"])],
        last_trgo_to_break_irq_us=elapsed / 170,
        last_observation_end_to_irq_us=delta(
            tl["break_first_irq_tick"], last["observation_end_tick"]
        )
        / 170,
        ccr4=probe["trigger"],
        nominal_irq_phase=(elapsed + probe["trigger"]) % ticks,
        physical_sd_edge_time_known=False,
    )


def sweep(count, ccr4):
    # Sensitivity to bus and scheduler alignment, not an actual gate measurement.
    fw = firmware(ELF)
    assert (
        bytes(fw.cpu.mem_read(0x08000000, len(ELF.with_suffix(".bin").read_bytes())))
        == ELF.with_suffix(".bin").read_bytes()
    )
    duties = set()
    for bus in (250, 320, 322, 323, 325, 350):
        for offset in range(32):
            phase = 0
            for frame in range(count):
                mhz = 5 * ((frame + offset) // 32)
                phase += mhz * 67109 // 250
                magnitude = int(archived_peak(mhz) * math.sqrt(3) * 32767 / bus)
                command = fw.call("MCM_Rev_Park_Generic", magnitude << 16, phase >> 16)
                compares, _ = duty_plan(fw, command)
                assert compares[3] == ccr4
                duties.add(compares[:3])
    return dict(
        carriers_evaluated=count * 32 * 6,
        compare_sets=sorted(duties),
        basis="Compiled 1224 Park and PWM with modeled 5 mHz steps every 32 periods, six bus values and 32 offsets",
    )


if __name__ == "__main__":
    test = isolated(OUT / "saleae_startup_1224_ccm")
    latched = OUT / "saleae_startup_1224_latched"
    records = [snapshot(OUT / "saleae_startup_1224_ccm"), snapshot(latched)]
    assert records[0]["status"] == "early_exit"
    assert records[1]["unchanged"] and records[1]["status"] == "cpu_fault"
    replay = {
        event: emulate(latched, event) for event in ("ok", "sd_low", "break", "moe_off")
    }
    trip = load_run(OUT / "vf_adc_advance_50hz_20261213_230632_450799/capture")
    assert test["window_us"] < trip["nominal_span_first_to_last_us"]
    model = sweep(trip["post_bootstrap_samples"], trip["ccr4"])
    print(
        json.dumps(
            dict(
                isolated=test,
                powered=trip,
                offline=model,
                diagnostic_records=records,
                simulated_inputs=replay,
            ),
            indent=2,
        )
    )
