"""Build a temporary native diagnostic variant. No device I/O or deployment."""
import json
import tempfile
from pathlib import Path

import prepare_air56_start_pulses as builder
import verify_air56_break_adc_timeline as timeline
import verify_air56_sd_edges as edges
from air56_capture_archive import decode_v_probe
from prepare_air56_regular_adc_slot import stage_release
from prepare_air56_scalar_ramp50 import TASKS, ROOT, digest
from prepare_air56_sd_edges import OUT as BASE, PAIR
from prepare_air56_vf_shadow import once

IRQ = Path("Src/stm32g4xx_mc_it.c")


def separate_driver_fault(source):
    # PA6 carries the driver's SD signal. OC and UVLO can both assert SD.
    # The MCSDK driver protection handler also calls PWMC_SwitchOffPWM.
    return once(source, "    PWMC_OCP_Handler(&PWM_Handle_M1._Super);",
                "    PWMC_DP_Handler(&PWM_Handle_M1._Super);")


def monitored_tasks(source):
    source = once(freeze_first_trip(source), '#include "air56_trip_history.inc"',
                  '#include "air56_trip_history.inc"\n#include "air56_idle_watch.inc"')
    return once(source, """      return R3_2_SetADCSampPointPolarization(pwmcHandle[M1]);
    }
    return MC_NO_FAULTS;""", """      return R3_2_SetADCSampPointPolarization(pwmcHandle[M1]);
    }
    AIR56_IdleObserve();
    return MC_NO_FAULTS;""")


def verify_idle_watch(elf):
    from verify_air56_lso_timing_aspep import Firmware, DWT
    fw = Firmware(elf)
    fw.cpu.mem_map(timeline.GPIOA, 0x1000)
    s = fw.sym
    record = s["air56_idle_watch"]
    fw.put(s["PWM_Handle_M1"] + 0x7a, 0, "B")
    fw.put(s["Mci"] + 25, 10, "B")
    fw.put(timeline.TIM1_BDTR, 0x1000)
    fw.put(timeline.GPIOA + 0x10, timeline.SD)
    fw.put(DWT, 0xffff9000)

    def observe(a, b, gap=10624):
        fw.put(DWT, (fw.get(DWT) + gap) & 0xffffffff)
        fw.put(s["air56_trip_raw_pair"], a | (b << 16))
        bdtr = fw.get(timeline.TIM1_BDTR)
        fw.call("AIR56_IdleObserve")
        assert fw.get(timeline.TIM1_BDTR) == bdtr
        data = fw.words(record, 17)
        assert not data[0] & 1
        return data

    assert observe(33088, 33104)[1:3] == (1, 0)
    fw.put(record + 4, 16000)  # Skip the rest of the warmup in the fixture.
    peak = observe(34976, 35024)
    assert peak[5:11] == (3808, 1, 33088 | (33104 << 16), 34976 | (35024 << 16), 0, 0)
    assert peak[14:] == (1, 0, 1)
    recovered = observe(33088, 33104)
    assert recovered[9:11] == (33088 | (33104 << 16), 1)
    assert observe(40000, 40000, 21248)[1:3] == (1, 2)
    for location, value, fmt in ((timeline.TIM1_BDTR, 0x9000, "I"),
                                 (s["Mci"] + 25, 4, "B"),
                                 (s["PWM_Handle_M1"] + 0x7a, 4, "B"),
                                 (s["air56_lso_trace"] + 4, 1, "I")):
        old = fw.get(location, fmt)
        fw.put(record + 4, 16000)
        fw.put(location, value, fmt)
        ignored = observe(0, 0)
        assert ignored[1] == 0 and ignored[5:] == recovered[5:]
        fw.put(location, old, fmt)
    fw.put(record + 4, 16000)
    assert observe(42000, 42000)[16] == 1
    missed = observe(33088, 33104, 21248)
    assert missed[10] == missed[16] == 0
    return dict(sum_step=peak[5], successor_preserved=True, excluded_cases=4)


def verify_fault_sources(elf, driver_mask):
    timeline.ELF, timeline.PAIR = elf, PAIR
    results = {}
    for mode in ("break_only", "adc_only", "overlap"):
        if mode == "break_only":
            link = timeline.start_capture()
            link.fw.put(timeline.GPIOA + 0x10, 0)
            timeline.inject_break_irq(link, 40000)
        else:
            link, _, _ = timeline.replay(*timeline.original_capture(), mode)
        fw, pwm = link.fw, link.s["PWM_Handle_M1"]
        assert not fw.get(timeline.TIM1_BDTR) & timeline.MOE
        assert fw.get(timeline.TIM1 + 0x0C) & timeline.BIF
        # The scheduler is stubbed by the IRQ fixture. Consume the pending
        # driver flag as TSK_SafetyTask_PWMOFF does and verify the sticky bits.
        mask = fw.call("PWMC_IsFaultOccurred", pwm)
        assert mask == (0 if mode == "adc_only" else driver_mask), (mode, mask)
        assert fw.call("PWMC_IsFaultOccurred", pwm) == 0
        fw.call("MCI_FaultProcessing", link.mc, mask, (~mask) & 0xffff)
        history = fw.get(link.mc + 34, "H")
        assert history == (mask | (0 if mode == "break_only" else 0x40)), (mode, history)
        results[mode] = hex(history)
    return results


def freeze_first_trip(source):
    # Keep both probe pages in the same epoch as the frozen trip history.
    return once(source, """  if (air56_current_probe_frame) { AIR56_RecordCurrentProbe(&PWM_Handle_M1, false); }
  if (air56_lso_trace.active && !air56_trip_saved) { AIR56_RecordHistory(measured, PWM_Handle_M1._Super.Sector, false); }""",
                """  if (air56_lso_trace.active && !air56_trip_saved)
  {
    if (air56_current_probe_frame) { AIR56_RecordCurrentProbe(&PWM_Handle_M1, false); }
    AIR56_RecordHistory(measured, PWM_Handle_M1._Super.Sector, false);
  }""")


def post_trip(elf):
    timeline.ELF, timeline.PAIR = elf, PAIR
    trip, original = timeline.original_capture()
    link, _, record = timeline.replay(trip, original, "adc_only", post_trip_frame=True)
    probe = decode_v_probe(bytes(link.fw.cpu.mem_read(link.s["air56_v_probe"], 32)), record["start_ms"])
    assert record["last_adc"]["rank1"]["jdr"] == original["rank1"]
    assert probe["zero_v"] == original["zero_v"]
    return probe


def verify_candidate(elf):
    import verify_air56_scalar_ramp50 as scalar
    import verify_air56_vf_reference as ref
    import verify_air56_regular_adc_slot as regular
    import verify_air56_off_dwt_schedule as off

    for module in (scalar, ref, regular, off):
        module.ELF, module.PAIR = elf, PAIR
    assert regular.check_safety_timeout()
    scheduled = off.schedule_cases()
    assert scheduled["cases"] == 64 and scheduled["iterations"] == 512
    scalar.interlocks()
    short = scalar.ramp(5, 5000)
    long = scalar.ramp(50, 22000, ref.archived_peak)
    assert short["timer"] and long["timer"] and long["points"][-1]["frequency_Hz"] == 50
    return dict(scheduled=scheduled, interlocks=True, adc_timeout=True,
                emulated_stop_ms=[short["stop_ms"], long["stop_ms"]])


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    original = BASE / "image/ACIM-AIR56B2-LSO_FOC.elf"
    before = post_trip(original)
    assert not before["same_frame_overcurrent"], before
    before_masks = verify_fault_sources(original, 0x40)
    with tempfile.TemporaryDirectory(dir=ROOT / "artifacts") as tmp:
        target = Path(tmp) / "offline"
        stage_release(BASE, target, PAIR)
        tasks = target / TASKS
        monitor = target / "Inc/air56_idle_watch.inc"
        monitor.write_bytes(Path(__file__).with_name(monitor.name).read_bytes())
        tasks.write_text(monitored_tasks(tasks.read_text(encoding="utf-8")), encoding="utf-8")
        irq = target / IRQ
        irq.write_text(separate_driver_fault(irq.read_text(encoding="utf-8")), encoding="utf-8")
        builder.OUT = target
        try:
            builder.build()
        except Exception:
            log = target / "build_make.log"
            if log.exists():
                print(log.read_text(errors="replace")[-2000:])
            raise
        candidate = target / "image" / original.name
        assert digest(candidate.with_suffix(".bin")) != digest(original.with_suffix(".bin"))
        after = post_trip(candidate)
        after_masks = verify_fault_sources(candidate, 0x400)
        idle = verify_idle_watch(candidate)
        _, expected = timeline.original_capture()
        assert after["same_frame_overcurrent"] and after["rank1"] == expected["rank1"]
        assert after["v_by_adc"] == expected["v_by_adc"]
        edges.ELF = candidate
        cases = edges.edge_replay()
        checks = verify_candidate(candidate)
        print(json.dumps(dict(baseline=before, corrected=after, edge_cases=len(cases),
                              candidate_tests=checks, candidate_binary=digest(candidate.with_suffix(".bin")),
                              original_history=before_masks, corrected_history=after_masks,
                              original_irq_sha256=digest(BASE / IRQ), candidate_irq_sha256=digest(irq),
                              original_sha256=digest(BASE / TASKS), candidate_sha256=digest(tasks),
                              idle_watch=idle, idle_watch_sha256=digest(monitor), installed=False), indent=2))


if __name__ == "__main__":
    main()
