"""Replay the 2334 trip and execute the precharge ADC interrupts in Cortex-M4 emulation."""
import json
import math
import shutil
import subprocess
from functools import lru_cache

from elftools.elf.elffile import ELFFile

import verify_air56_lso_start_record as startup
import verify_air56_lso_adc_window as adc
import verify_air56_vf_comparison as vf
from prepare_air56_bootstrap import BASE, NEW, OLD, OUT, ROOT, RUN, digest
from read_air56_lso_capture import AMP, decode, decode_axis_sample, decode_trip, page_data
from verify_air56_adc_zero import calibration_test, polarize
from verify_air56_lso_step_window import page
from verify_air56_lso_timing_aspep import Firmware, TIM1
from verify_air56_st_lso_reference import BIN, NAME
from motor_identification.model import MotorParameters, MotorState, _step

ADC1, ADC2 = 0x50000000, 0x50000100
HALF = 5312
CAP = RUN / "capture"
IMAGE = OUT / "image"
ELF = IMAGE / (NAME + ".elf")
LEGACY = BASE / "image" / ELF.name
SECTOR = 122  # existing MCSDK PWMC_Handle_t layout
ZERO_NAMES = ("PhaseAOffset", "PhaseBOffset", "PhaseCOffset", "PhaseBAdc1Offset")


@lru_cache(None)
def member(elf, key):
    with elf.open("rb") as stream:
        locations = {die.attributes["DW_AT_data_member_location"].value
                     for unit in ELFFile(stream).get_dwarf_info().iter_CUs()
                     for die in unit.iter_DIEs() if die.tag == "DW_TAG_member"
                     and die.attributes["DW_AT_name"].value == key.encode()}
    assert len(locations) == 1, (key, locations)
    return locations.pop()


def evidence():
    epoch, header = page_data((CAP / "page_000.bin").read_bytes(), 0)
    def payload(n):
        return page_data((CAP / f"page_{n:03}.bin").read_bytes(), n, epoch)[1]

    raw = (CAP / "capture.bin").read_bytes()
    meta, _ = decode(raw)
    assert header + payload(1)[:len(raw)-len(header)] == raw
    start = meta["start_ms"]
    assert start & 65535 == epoch
    event = decode_trip(payload(257) + payload(258), start)
    before = decode_axis_sample(payload(267), start)
    assert event["sample_index"] == 3 and event["adc_phases"] == ("V", "W")
    assert before["sector"] == 5 and before["previous_vd_counts"] == 0
    assert before["six_outputs_enabled"] and before["moe"]
    assert event["timer_at_fault_handler"]["ccr"][:3] == (2656,) * 3
    assert not event["phase_threshold_crossings"] and event["vector_threshold_crossed"]
    # The fourth zero is absent from LCP1. V is the directly measured, unsaturated axis here.
    v = event["phase_counts"][1]
    assert abs(v) < 32767
    zeros = (*event["offset_counts"], event["jdr1"][0] + v)
    assert zeros == (33043, 32950, 33065, 33017)
    return event, before, zeros


def bench(elf, zeros):
    startup.NEW = OLD if elf == LEGACY else NEW
    link, _, _ = startup.startup_fixture(elf, caps=3)
    fw, s = link.fw, link.s
    pwm = s["PWM_Handle_M1"]
    fw.cpu.mem_map(ADC1, 0x1000)
    fw.put(s["pwmcHandle"], pwm)
    for axis in ("Iq", "Id"):
        fw.call("PID_HandleInit", s["PID" + axis + "Handle_M1"])
    for key, zero in zip(ZERO_NAMES, zeros):
        fw.put(pwm + member(elf, key), zero)
    fw.put(TIM1 + 0x2c, HALF)
    fw.put(TIM1 + 0x20, 0x555)
    fw.put(TIM1 + 0x40, 5184)
    fw.put(pwm + SECTOR, 4, "B")
    return link, pwm


def conversion(link, pwm, values):
    fw = link.fw
    fw.call("R3_2_TIMx_UP_IRQHandler", pwm)
    channels = tuple((fw.get(base + 0x4c) >> 9) & 31 for base in (ADC1, ADC2))
    for base, raw in zip((ADC1, ADC2), values(channels)):
        fw.put(base + 0x80, raw)
        fw.put(base + 0x4c, 0)
        fw.put(base, 0x40)  # JEOS on both ADCs
    fw.put(TIM1 + 0x10, 0)  # update serviced before this conversion
    fw.call("ADC1_2_IRQHandler")


def model(elf, zeros, idle_periods):
    link, pwm = bench(elf, zeros)
    fw = link.fw
    m = json.loads((BASE / "AIR56B2_profile.json").read_text())["motor"]
    motor = MotorParameters(m["Rs"], m["Rr"], m["Lls"], 1.5*m["Lms"], m["inertia"]/1e6,
                            m["friction"]/1e6, m["polesPairs"], 1.35, .01)
    assert m["Lls"] == m["Llr"]
    state, alpha, beta = MotorState(), 0., 0.
    def inputs(channels):
        u, v, w = alpha, (-alpha + math.sqrt(3)*beta)/2, (-alpha - math.sqrt(3)*beta)/2
        pins = {(1, 1): (zeros[0], u), (2, 7): (zeros[1], v),
                (2, 6): (zeros[2], w), (1, 7): (zeros[3], v)}
        return [16*round((z-i/AMP)/16) for z, i in
                (pins[unit, ch] for unit, ch in enumerate(channels, 1))]
    fw.put(link.mc+25, 0, "B")  # IDLE with MOE clear
    fw.put(TIM1+0x44, fw.get(TIM1+0x44) & ~0x8000)
    for _ in range(idle_periods):
        conversion(link, pwm, inputs)
    fw.call("R3_2_TurnOnLowSides", pwm, 0)
    fw.put(link.mc+25, 16, "B")
    assert fw.words(TIM1+0x34, 3) == (0, 0, 0) and fw.get(TIM1+0x44) & 0x8000
    duties, norms = [], []
    for tick in range(160):
        active = fw.words(TIM1+0x34, 3)  # previous preload takes effect on update
        u, v, w = [x * 326 / HALF for x in active]
        conversion(link, pwm, inputs)
        duties.append(fw.words(TIM1+0x34, 3))
        assert fw.get(TIM1+0x44) & 0x8000
        state, alpha, beta = _step(motor, state, (2*u-v-w)/3, (v-w)/math.sqrt(3), 0., 1/16000, False)
        norms.append(math.hypot(alpha, beta))
    worst = max(max(row)-min(row) for row in duties)
    if elf == LEGACY:
        assert worst > 0 and max(norms) > .05
    else:
        assert all(row == (0, 0, 0) for row in duties) and max(norms) == 0.
        start = fw.get(link.trace+12)
        link.fw.call("air56_capture_finish", 1, link.now)
        fw.put(TIM1+0x44, fw.get(TIM1+0x44) & ~0x8000)
        axis = decode_axis_sample(page(link, 270, start), start)
        assert axis["present"] and axis["moe"] and axis["programmed_ccr"][:3] == [0]*3
    return dict(idle_periods=idle_periods, first_ccr=duties[0], last_ccr=duties[-1],
                max_commanded_line_voltage_V=worst*326/HALF, model_peak_A=max(norms),
                model_final_alpha_beta_A=[alpha,beta])


def replay(elf, zeros, event, before, bootstrap=False):
    link, pwm = bench(elf, zeros)
    fw = link.fw
    if bootstrap:
        fw.put(link.mc+25, 16, "B")
        fw.call("R3_2_TurnOnLowSides", pwm, 0)
    else:
        fw.call("R3_2_SwitchOnPWM", pwm)
        def zero_frame(ch):
            assert ch == (1,7)
            return before["raw_jdr"]
        conversion(link, pwm, zero_frame)
        assert fw.get(TIM1+0x44) & 0x8000
        # The record has no independent data for the intervening conversion.
        fw.put(link.trace + member(elf, "injected_samples"), 2)
    fw.put(pwm+SECTOR, 0, "B")
    def trip_frame(ch):
        assert ch == (7,6)
        return event["jdr1"]
    conversion(link, pwm, trip_frame)
    assert not fw.get(TIM1+0x44) & 0x8000 and fw.get(link.trace+28) == 0x40
    if bootstrap:
        assert fw.get(link.trace + 20) == 4
        assert fw.get(link.s["air56_start_record"] + member(elf, "terminal_faults"), "H") & 0x40
    trip = decode_trip(bytes(fw.cpu.mem_read(link.s["air56_trip_record"],64)), fw.get(link.trace+12))
    assert trip["phase_counts"] == event["phase_counts"] and trip["sample_index"] == (1 if bootstrap else 3)
    return trip["phase_counts"]


def calibration_interrupts(zeros):
    link, pwm = bench(ELF, zeros)
    fw = link.fw
    fw.put(link.mc+25, 0, "B")
    fw.put(TIM1+0x20, 0)
    fw.put(pwm+member(ELF, "pFctSetADCSampPointSectX"), fw.sym["R3_2_SetADCSampPointPolarization"])
    for sector, name, pins in ((4, "AB", (1,7)), (0, "C", (7,6))):
        fw.put(pwm+member(ELF, "PolarizationSector"), sector, "B")
        fw.put(pwm+member(ELF, "PolarizationCounter"), 0, "B")
        fw.put(pwm+SECTOR, sector, "B")
        fw.put(pwm, fw.sym["R3_2_HFCurrentsPolarization" + name])
        fw.call("R3_2_SwitchOnPWM", pwm)
        def raw(channels):
            assert channels == pins
            return (32768,32768)
        for _ in range(16):
            conversion(link, pwm, raw)
            assert not fw.get(TIM1+0x20) & 0x555
            assert fw.get(TIM1+0x40) == HALF-1
        assert fw.get(pwm+member(ELF, "PolarizationCounter"), "B") == 16


def main():
    IMAGE.mkdir(exist_ok=True)
    shutil.copyfile(OUT / "STM32CubeIDE/Debug" / ELF.name, ELF)
    for kind, ext in (("binary", ".bin"), ("ihex", ".hex")):
        subprocess.run([str(BIN / "arm-none-eabi-objcopy"), "-O", kind, ELF, ELF.with_suffix(ext)], check=True)
    shutil.copyfile(OUT / "build/uno/UNOQ_MOTOR.ino.elf-zsk.bin", IMAGE / "UNOQ-LSO_CAPTURE.elf-zsk.bin")
    event, before, zeros = evidence()
    cases = {elf.parent.parent.name: [model(elf, zeros, idle) for idle in (0, 160, 1600)] for elf in (LEGACY, ELF)}
    for elf in (LEGACY, ELF):
        replay(elf, zeros, event, before)
    replay(ELF, zeros, event, before, bootstrap=True)
    calibration_interrupts(zeros)
    for expected, all_sectors in zip(([0,0],[320,-144],[-224,480]), calibration_test(ELF)):
        assert all_sectors == [expected]*6
    dwt, _ = Firmware(ELF).off_dwt_fixture()
    assert len(dwt) == 64 and max(dwt) < 4000
    for header in ("air56_st_lso_limits.h","drive_parameters.h","air56_lso_field_guard.h","air56_adc_pair.h"):
        assert digest(OUT / "Inc" / header) == digest(BASE / "Inc" / header)
    vf.ELF, vf.NEW = ELF, NEW
    commands = vf.wire_checks()
    adc.test_ccm_startup(ELF)
    hmi = adc.load("bootstrap_hmi", OUT / "web_hmi/server.py")
    assert hmi.AppState.trial_command_check(None, "LSO PAGE 270")[0]
    assert not hmi.AppState.trial_command_check(None, "LSO PAGE 271")[0]
    startup.NEW = NEW
    nominal = adc.model_from_timer(ELF, OUT, 326, caps=3, use_adc_irq=True, prepare_feedback=polarize,
                                   startup_limit_V=26, settled_from_s=3, report_speed_deviation=True)
    assert nominal["first_fault"] == 0 and nominal["first_run_ms"] and nominal["stop_ms"] == 5000
    saved = json.loads((OUT / "preserved_inputs_sha256.json").read_text())
    for path, expected in saved.items():
        assert digest(ROOT / path) == expected, path
    a, b, _ = event["phase_counts"]
    vector = math.sqrt(4*(a*a+a*b+b*b)/3)*AMP
    result = dict(pair=NEW, passed=True, cases=cases, nominal_after_bootstrap=nominal,
                  commands=commands, recorded_vector_A=vector,
                  recorded_phase_A=event["phase_nominal_A"], phase_zeros_U1_V2_W2_V1=zeros,
                  modeled_bus_V=326, modeled_f_pwm_Hz=16000, archive_files_checked=len(saved),
                  limits_unchanged=True, nominal_current_trip_A=1.35, off_emulated_cases=len(dwt),
                  off_emulated_max_instructions=max(dwt), actual_target_DWT_pending=True,
                  hardware_commands=0, installed=False, images_sha256={f.name:digest(f) for f in IMAGE.iterdir()})
    (OUT / "verification.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
