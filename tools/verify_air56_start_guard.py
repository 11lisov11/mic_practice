"""One PC regression gate for the actual AIR56 startup, ADC, PWM and host binaries."""
import json
import re
import tempfile
from pathlib import Path
from unittest.mock import patch

from unicorn import UC_HOOK_MEM_WRITE, arm_const as arm

import verify_air56_adc_epoch as epoch
import verify_air56_adc_zero as zero
import verify_air56_break_adc_timeline as tl
import verify_air56_break_history as history
import verify_air56_calibration_frames as frames
import verify_air56_calibration_hmi as bus
import verify_air56_lso_adc_pair as adc
import verify_air56_lso_adc_window as window
import verify_air56_pwm_commit as commit
import verify_air56_scalar_ramp50 as scalar
import verify_air56_timing_pair as tests
from prepare_air56_start_guard import BASE, ELF, OLD, OUT, PAIR, ROOT, SERVICE_PAIR, TRANSFORMS, UNO, digest, fingerprint
from prepare_air56_timing_pair import ELF as SERVICE_ELF
from read_air56_lso_capture import decode_adc_pair
from verify_air56_lso_timing_aspep import DWT, Firmware, TIM1
from verify_air56_vf_reference import archived_peak


def metadata():
    pre = json.loads((OUT/"prebuild.json").read_bytes())
    assert pre == fingerprint(OUT)
    for name, edit in TRANSFORMS.items():
        assert edit((BASE/name).read_text(encoding="utf-8")) == (OUT/name).read_text(encoding="utf-8")
    assert digest(ROOT/"tools/air56_start_guard.inc") == digest(OUT/"Inc/air56_start_guard.inc")
    for name in ("Inc/air56_st_lso_limits.h", "Src/main.c", "Src/mc_config.c",
                 "Src/regular_conversion_manager.c", "Inc/air56_adc_pair.h"):
        assert digest(OUT/name) == digest(SERVICE_ELF.parents[1]/name)
    assert not re.search(r"(error|warning):", (OUT/"build_make.log").read_text(errors="replace"))
    build = OUT/"build/uno"
    manifest = json.loads((build/"unoq_mcsdk_scalar.build-manifest.json").read_text(encoding="utf-8-sig"))
    assert manifest["firmware_build_id"] == PAIR[0] and manifest["rpc_schema_version"] == 3
    assert json.loads((build/"llext-check.json").read_text(encoding="utf-8-sig"))["pass"]
    for entry in manifest["artifacts"]:
        assert digest(build/entry["file"]) == entry["sha256"].lower()
    assert digest(build/manifest["flash_artifact"]) == digest(OUT/"image"/UNO)
    assert digest(ELF) == digest(OUT/"STM32CubeIDE/Debug"/ELF.name)
    ram = re.search(r"Global variables use (\d+) bytes .*leaving (\d+) bytes", (OUT/"build_uno.log").read_text())
    return dict(images={f.name:digest(f) for f in (OUT/"image").iterdir() if f.is_file()},
                source_manifest=digest(OUT/"prebuild.json"), uno_static_bytes=int(ram[1]),
                uno_remaining_bytes=int(ram[2]), web_server=digest(OUT/"web_hmi/server.py"))


def transition(elf, pair, *, delay=0, divider=0, fault=True):
    """Model the hardware MOE clear, recovered PA6, pending BIF and the actual IRQ.
    Keep the real scheduler and all R3_2 output functions in this test.
    """
    tl.ELF, tl.PAIR = elf, pair
    with patch.object(scalar.Bench, "real_pwm_off", True, create=True):
        link = tl.start_capture(at_bootstrap=True)
    fw, s = link.fw, link.s
    fw.put(s["hMFTaskCounterM1"], divider, "H")
    fw.put(s["hBootCapDelayCounterM1"], delay, "H")
    writes = []
    def record(cpu, access, address, size, value, data):
        if value & tl.MOE:
            writes.append(hex(cpu.reg_read(arm.UC_ARM_REG_PC)))
    fw.cpu.hook_add(UC_HOOK_MEM_WRITE, record, begin=tl.TIM1_BDTR, end=tl.TIM1_BDTR)
    if fault:
        tl.inject_break_irq(link, 10000, real_scheduler=True)
    else:
        fw.call("MC_Scheduler")
    state = fw.get(link.mc+25, "B")
    active = bool(fw.get(tl.TIM1_BDTR) & tl.MOE)
    past = fw.call("MCI_GetOccurredFaults", link.mc)
    if elf == ELF and fault:
        assert not writes and not active and past == 0x400 and state == 16
        assert fw.get(s["hMFTaskCounterM1"], "H") == divider
        assert fw.get(s["hBootCapDelayCounterM1"], "H") == delay
        # Consume the driver's transient flag. Even when the next safety
        # pass clears CurrentFaults, PastFaults must still inhibit restart.
        assert fw.call("PWMC_IsFaultOccurred", s["PWM_Handle_M1"]) == 0x400
        fw.call("MCI_FaultProcessing", link.mc, 0, 0xffff)
        for _ in range(6):
            fw.call("MC_Scheduler")
        assert not fw.get(link.trace+4) and fw.get(link.mc+25, "B") in (10,11)
        assert not writes and not fw.get(tl.TIM1_BDTR) & tl.MOE
    else:
        assert writes and active and state == 4 and not past
    return dict(delay=delay, divider=divider, state=state, moe=active, past=hex(past), enable_writes=writes)


def guard_matrix():
    # The event arriving during the write may leave a transient MOE request.
    # This tests the final software state, not the physical duration of a pulse.
    scenarios = ("healthy", "bif", "b2if", "sd_low", "no_irq", "no_bke", "polarity",
                 "filter", "auto_enable", "routing", "active", "past", "during_write")
    paths = ("R3_2_TurnOnLowSides", "R3_2_SwitchOnPWM",
             "R3_2_RLTurnOnLowSides", "R3_2_RLSwitchOnPWM")
    for fn in paths:
        for cause in scenarios:
            fw = Firmware(ELF)
            fw.cpu.mem_map(tl.GPIOA, 4096)
            fw.put(tl.GPIOA+16, 0 if cause=="sd_low" else 64)
            fw.put(TIM1+12, 0 if cause=="no_irq" else 128)
            fw.put(TIM1+0x60, 1 if cause=="routing" else 0x201)
            fw.put(tl.TIM1_SR, {"bif":128, "b2if":256}.get(cause,0))
            flip = {"no_bke":4096, "polarity":8192, "filter":65536, "auto_enable":16384}
            fw.put(tl.TIM1_BDTR, 0x93000 ^ flip.get(cause,0))
            mc = fw.sym["Mci"]
            if cause in ("active","past"):
                fw.put(mc+(32 if cause=="active" else 34), 64, "H")
            requests = []
            def record(cpu, access, address, size, value, data):
                if value & tl.MOE:
                    requests.append(True)
                    if cause == "during_write":
                        fw.put(tl.TIM1_SR, tl.BIF)
            fw.cpu.hook_add(UC_HOOK_MEM_WRITE, record, begin=tl.TIM1_BDTR, end=tl.TIM1_BDTR)
            fw.call(fn, fw.sym["PWM_Handle_M1"], 0)
            assert bool(requests) == (cause in ("healthy","during_write")), (fn,cause)
            assert bool(fw.get(tl.TIM1_BDTR) & tl.MOE) == (cause=="healthy"), (fn,cause)
            assert bool(fw.call("MCI_GetFaultState",mc)) == (cause!="healthy")
            assert fw.cpu.reg_read(arm.UC_ARM_REG_PRIMASK) == 0
    return dict(paths=paths, cases_per_path=len(scenarios), cases=scenarios)


def fault_updates():
    for initial in (0, 1):
        fw = Firmware(ELF)
        mc = fw.sym["Mci"]
        writes = []
        def watch(cpu, access, addr, size, value, data):
            writes.append(cpu.reg_read(arm.UC_ARM_REG_PRIMASK))
        fw.cpu.hook_add(UC_HOOK_MEM_WRITE, watch, begin=mc+32, end=mc+35)
        fw.cpu.reg_write(arm.UC_ARM_REG_PRIMASK, initial)
        for cause in (0x40, 0x400, 1):
            fw.call("MCI_FaultProcessing", mc, cause, 0)
            assert fw.cpu.reg_read(arm.UC_ARM_REG_PRIMASK) == initial
        assert fw.call("MCI_GetOccurredFaults",mc) == 0x441
        fw.put(mc+25, 11, "B")
        assert not fw.call("MCI_FaultAcknowledged", mc)
        fw.call("MCI_FaultProcessing", mc, 0, 65535)
        assert fw.call("MCI_FaultAcknowledged", mc)
        assert fw.cpu.reg_read(arm.UC_ARM_REG_PRIMASK) == initial
        assert fw.call("MCI_GetOccurredFaults", mc) == 0
        assert writes and all(writes)


def calibration(elf, stale):
    fw = Firmware(elf)
    fw.cpu.mem_map(zero.REG,4096)
    pwm = fw.sym["PWM_Handle_M1"]
    zero.polarize(fw, pwm, stale_ab=stale)
    return [fw.get(pwm+pos) for pos in (0x88,0x8c,0x90,0xa4)]


def adc_guards():
    correct = calibration(ELF, False)
    wrong = calibration(BASE/"image"/ELF.name, True)
    assert correct == [32800,33008,32864,32704] and wrong != correct
    assert calibration(ELF, True) == correct
    for running in (False, True):
        fw = Firmware(ELF)
        fw.put(TIM1, int(running))
        fw.put(TIM1+0x2c, 5312)
        fw.calculate_dwt = True
        # Small ARR accelerates the no-CC1 timeout in the instruction clock.
        if running:
            fw.put(TIM1+0x2c, 256)
        flag = 0x20007e00
        fw.call("waitForPolarizationEnd", TIM1, flag, 1, flag+4)
        assert fw.get(flag,"H") == 1
    tl.ELF, tl.PAIR = ELF, PAIR
    for state in (16,4,6):
        link = tl.start_capture(at_bootstrap=True) if state == 16 else tl.start_capture()
        fw = link.fw
        fw.put(link.mc+25,state,"B")
        fw.put(DWT, 0x110)
        for age in (339999,340000):
            fw.put(link.s["air56_adc_stamp"],(0x110-age)&0xffffffff)
            fw.call("AIR56_LsoWatchAdc")
            assert bool(fw.get(tl.TIM1_BDTR)&tl.MOE) == (age < 340000)
        raw = bytes(fw.cpu.mem_read(link.s["air56_adc_pair"],32))
        assert decode_adc_pair(raw,fw.get(link.trace+12))["origin"] == "adc_stale"
    assert zero.calibration_test(ELF) == [[[a,b]]*6 for a,b in ((0,0),(320,-144),(-224,480))]
    partial = [zero.partial_test(n,done) for n in ((15,16),(16,15)) for done in (False,True)]
    faults = {case:adc.injected(case,caps=3) for case in
              ("complete","late","missing","overflow","uev_pending","next_update")}
    return dict(before_stale=wrong, corrected=correct, incomplete=partial, adc_cases=faults,
                age_wrap_states=[16,4,6], stopped_timer=True, missing_cc1=True,
                preemption=epoch.preempt_after_validation(ELF,PAIR), queues=epoch.pending_queue())


def verify():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    meta = metadata()
    for module in (tl, tests, tests.live, tests.regular, tests.diag, epoch, scalar):
        module.OUT, module.ELF, module.PAIR = OUT, ELF, PAIR
    for module in (zero,adc):
        module.ELF, module.NEW = ELF,PAIR
    print("Reproducing the scheduler race on both earlier binaries",flush=True)
    old = [transition(SERVICE_ELF,SERVICE_PAIR), transition(BASE/"image"/ELF.name,OLD)]
    clean = transition(ELF,PAIR,fault=False)
    trips = [transition(ELF, PAIR, delay=d, divider=i) for d in (0,1,20) for i in range(4)]
    outputs = guard_matrix()
    fault_updates()
    print("Checking ADC calibration, deadline and channel ownership",flush=True)
    guards = adc_guards()
    for cause in ("normal","idle_pending","pending","trgo","aborted"):
        assert commit.exercise(ELF,cause) == commit.exercise(BASE/"image"/ELF.name,cause)
    assert commit.exercise(ELF,"normal",abort_during_write=True)["result"] == commit.DURATION
    wait = tests.survey(ELF)
    assert not wait["cases_masked_in_injected_window"]
    slots = tests.regular.test_regular()
    races = tests.reject_races(ELF)
    stack = tests.nested(OUT,PAIR)
    assert stack["margin"] > 0 and not stack["tick_stores"]
    print("Replaying the captured software trips and Break history",flush=True)
    replays = tests.replay_all()
    saved = history.break_only()
    masks = tests.diag.verify_fault_sources(ELF,0x400)
    idle = tests.diag.verify_idle_watch(ELF)
    print("Checking calibration, Uno decoder, UART and local web panel",flush=True)
    bus.BASE = OUT
    volts = bus.compare_voltage()
    with tempfile.TemporaryDirectory() as work:
        ref = digest(frames.ORIGINAL)
        frames.PAIR = PAIR
        calibration_web = frames.exercise(OUT,Path(work),True,simulated_pair=PAIR)
        frames.ui_case(OUT,Path(work))
        assert digest(frames.ORIGINAL) == ref
    packets = tests.live.tests(OUT,candidate_sha256=digest(ELF))
    host = tests.live.host_suite()
    print("Checking PWM windows and the averaged motor",flush=True)
    window.APERTURE = 184
    windows = scalar.pwm_windows()
    assert windows == 115712
    model = scalar.nominal_motor(archived_peak)
    assert metadata() == meta
    report = dict(pair=PAIR, passed=True, hardware_commands=0, installed=False, hardware_tests=False,
                  pc_only=True, physical_trip_cause=None, metadata=meta, before=old, normal=clean,
                  break_at_bootstrap=trips, output_guards=outputs, adc_guards=guards, regular_wait=wait,
                  slots=slots, races=races, stack_fixture=stack, software_trips=replays,
                  break_history=saved, masks=masks, idle=idle, ccm_bytes=tests.test_ccm_startup(ELF),
                  calibration=calibration_web, voltage_sweeps=volts, packets=packets,
                  host=host, pwm_windows=windows, acquisition_ticks=window.APERTURE, averaged_model=model)
    temp = OUT/"pc_verification.tmp"
    temp.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    temp.replace(OUT/"pc_verification.json")
    print("Verified offline",PAIR)


if __name__ == "__main__":
    verify()

