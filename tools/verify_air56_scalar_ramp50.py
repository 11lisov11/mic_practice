"""Exercise the release ELF and its UART protocol on a PC, without board access."""
import json
import math
import struct
import tempfile
from pathlib import Path

import verify_air56_trip_history as history
from prepare_air56_scalar_ramp50 import BASE, OUT, PAIR, ROOT, digest
from verify_air56_hmi_bounded_stop import load
from verify_air56_lso_adc_window import legal_window
from verify_air56_lso_timing_aspep import DWT, Firmware, TIM1
from verify_air56_lso_uno_capture import UnoExchange

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"


class Bench(UnoExchange):
    def poll(self, advance=1):
        self.now += advance
        self.fw.put(self.s["uwTick"], self.now)
        self.fw.put(DWT, (self.now * 170000) & 0xffffffff)
        self.fw.put(self.s["hMFTaskCounterM1"], 1, "H")
        self.fw.call("MC_Scheduler")


def setup(mode):
    link = Bench(ELF, PAIR[1], caps=3)
    link.qualify_link_and_bus()
    if mode == 3:
        assert link.send(8, 0, struct.pack("<BBIBB", 3, 1, 0, 1, 0xa6))[1][5] == 1
    return link


def ramp(hz, duration, target_peak=None, *, expected_mhz=None, observe=None):
    link = setup(3)
    drive = struct.pack("<I", hz * 1000)
    assert link.send(3, 1, drive)[1][31] == 1
    fw, s = link.fw, link.s
    link.emulate_running()
    fw.put(link.mc + 25, 4, "B")  # V/f executes in MCSDK START.
    points = []
    reached_target = False
    for ms in range(1, duration + 1):
        if ms % 50 == 0:
            packet = link.send(3, 1, drive)[0]
            assert packet[9] == 0
        else:
            link.poll()
        if ms % 2:
            continue
        fw.call("TSK_MediumFrequencyTaskM1")
        if ms == duration:
            break
        expected = (expected_mhz(ms // 2, hz) if expected_mhz is not None
                    else min(hz * 1000, ms // 2 * (5 if hz == 50 else 10)))
        freq = fw.get(s["air56_vf_millihz"], "H")
        assert freq == expected and fw.get(TIM1 + 0x44) & 0x8000, (ms, freq, expected)
        increment = fw.get(s["air56_vf_increment"])
        assert abs(increment * 16000 / 2**32 - freq / 1000) < .00015
        voltage = fw.get(s["air56_vf_voltage"], "h")
        assert 0 <= voltage <= 25886
        if observe is not None:
            observe(ms, freq, increment, voltage)
        phase_peak = voltage * 320 / (32767 * math.sqrt(3))
        target = (target_peak(freq) if target_peak is not None else
                  freq * .003 if freq <= 5000 else 15 + (freq - 5000) * (179.63 - 15) / 45000)
        target = min(target, 25886 * 320 / (32767 * math.sqrt(3)))
        assert abs(phase_peak - target) < .02, (ms, phase_peak, target)
        # A shaped ramp can finish between the final 2 s checkpoint and stop.
        first_target = not reached_target and freq == hz * 1000
        reached_target |= first_target
        if ms % 2000 == 0 or (expected_mhz is not None and first_target):
            points.append(dict(ms=ms, frequency_Hz=freq / 1000, phase_peak_V=round(phase_peak, 3)))
    assert reached_target
    assert fw.get(link.trace + 20) == 1 and not fw.get(TIM1 + 0x44) & 0x8000
    return dict(stop_ms=duration, timer=True, points=points)


def pwm_windows():
    fw = Firmware(ELF)
    pwm = fw.sym["PWM_Handle_M1"]
    fw.put(TIM1 + 0x2c, 5312)
    fw.put(fw.sym["air56_scalar_bias"], 1, "B")
    total = 0
    for magnitude, spacing in [(25886, 1), *[(v, 64) for v in range(1600, 25886, 500)]]:
        for angle in range(0, 65536, spacing):
            alpha_beta = fw.call("MCM_Rev_Park_Generic", magnitude << 16, angle)
            assert fw.call("PWMC_SetPhaseVoltage", pwm, alpha_beta) == 0, (magnitude, angle)
            u, v, w, trigger = fw.words(TIM1 + 0x34, 4)
            sector = fw.get(pwm + 122, "B")
            assert legal_window((u, v, w), trigger, sector), (magnitude, angle)
            total += 1
    return total


def nominal_motor(target_peak=None):
    from motor_identification.model import MotorParameters, MotorState, _step
    m = json.loads((OUT/"AIR56B2_profile.json").read_text())["motor"]
    motor = MotorParameters(m["Rs"], m["Rr"], m["Lls"], 1.5*m["Lms"], m["inertia"]/1e6,
                            m["friction"]/1e6, m["polesPairs"], 1.35, .01)
    fw = Firmware(ELF)
    pwm = fw.sym["PWM_Handle_M1"]
    fw.put(fw.sym["air56_scalar_bias"], 1, "B")
    state = MotorState()
    peak = phase = 0.0
    root3 = math.sqrt(3)
    bus = 320
    step = 1/16000
    stride = 8
    for carrier in range(0, 22 * 16000, stride):
        mhz = min(50000, carrier // 32 * 5)
        volts = (target_peak(mhz) if target_peak is not None else
                 mhz * .003 if mhz <= 5000 else 15 + (mhz - 5000) * (179.63 - 15) / 45000)
        counts = min(25886, int(volts * root3 * 32767 / bus))
        phase = (phase + mhz / 1000 * step * stride) % 1
        alpha_beta = fw.call("MCM_Rev_Park_Generic", counts << 16, int(phase * 65536))
        assert fw.call("PWMC_SetPhaseVoltage", pwm, alpha_beta) == 0
        u, v, w, _ = [value * bus / 5312 for value in fw.words(TIM1 + 0x34, 4)]
        for _ in range(stride):
            state, a, b = _step(motor, state, (2*u-v-w)/3, (v-w)/root3, 0, step, False)
            peak = max(peak, math.hypot(a, b))
    rpm = state.omega_m * 60 / math.tau
    assert peak < 1.35 and 2600 < rpm < 3000, (peak, rpm)
    return dict(model="nominal averaged inverter from compiled CCR, no load", bus_V=bus,
                vector_peak_A=peak, terminal_model_rpm=rpm)


def interlocks():
    for mode, value in ((6, 50000), (3, 50001), (3, 49999)):
        link = setup(mode)
        link.send(mode, 1, struct.pack("<I", value))
        assert not link.fw.get(link.trace + 4)
    for fault in ("link", "retarget", "SD", "Break", "bus"):
        link = setup(3)
        assert link.send(3, 1, struct.pack("<I", 50000))[1][31] == 1
        link.emulate_running()
        if fault == "retarget":
            link.send(3, 1, struct.pack("<I", 5000))
        elif fault == "link":
            for _ in range(300):
                link.poll()
        else:
            if fault == "SD":
                link.fw.put(0x48000010, 0)
            elif fault == "Break":
                link.fw.put(TIM1 + 0x0c, 0)
            else:
                link.set_vbus(200)
            link.poll()
        assert not link.fw.get(TIM1 + 0x44) & 0x8000 and not link.fw.get(link.trace + 4), fault


def web_admission():
    web = load("air56_ramp50_hmi", OUT / "web_hmi/server.py")
    status = dict(fw_build=PAIR[0], mc_fw_build=PAIR[1], research_native_valid=1,
                  algorithm_selected=1, algorithm_requested=1, freq_cmd=50.0, mc_age_ms=10)
    assert web.DEFAULT_START_RUNLIMIT_SEC == 15.0
    assert web.scalar_ramp50_requested(status, 22)
    assert not web.scalar_ramp50_requested(status, 21)
    for rejected in (dict(algorithm_selected=2), dict(algorithm_requested=2), dict(freq_cmd=49.99),
                     dict(mc_age_ms=300), dict(mc_fw_build=2026120106), dict(research_native_valid=0)):
        assert not web.scalar_ramp50_requested({**status, **rejected}, 22)
    return True


def preserve_inputs():
    saved = json.loads((BASE/"preserved_inputs_sha256.json").read_text())
    for session in BASE.glob("vf_once_*"):
        for path in session.rglob("*"):
            if path.is_file():
                saved.setdefault(path.relative_to(ROOT).as_posix(), digest(path))
    for name, expected in saved.items():
        assert digest(ROOT/name) == expected, name
    (OUT/"preserved_inputs_sha256.json").write_text(json.dumps(saved, indent=2) + "\n")
    return len(saved)


def main():
    history.ELF, history.OUT, history.PAIR = ELF, OUT, PAIR
    report = {"pair": PAIR, "scalar_50": ramp(50, 22000), "scalar_5": ramp(5, 5000)}
    interlocks()
    report["web_admission"] = web_admission()
    report["pwm_window_cases"] = pwm_windows()
    report["nominal_motor"] = nominal_motor()
    report["current_trip"] = history.replay_bench_trip()
    report["adc_history"] = history.check_history(49, False)
    history.archive.ELF, history.archive.PAIR = ELF, PAIR
    with tempfile.TemporaryDirectory() as folder:
        report["archive"] = history.archive.test_archive(Path(folder))
    instructions, observer = Firmware(ELF).off_dwt_fixture()
    assert len(instructions) == len(observer) == 64
    report.update(passed=True, DWT_limit=4000, ADC_age_limit_us=2000, current_limit_A=1.35,
                  emulated_cases=64, physical_DWT_measured=False, hardware_commands=0,
                  max_emulated_instructions=max(instructions), limits_identical=(
                      digest(OUT/"Inc/air56_st_lso_limits.h") == digest(BASE/"Inc/air56_st_lso_limits.h")),
                  nested=history.nested(OUT, PAIR))
    assert report["limits_identical"] and report["nested"]["margin"] > 0 and not report["nested"]["tick_stores"]
    report["images_sha256"] = {p.name: digest(p) for p in (OUT/"image").iterdir()}
    report["web_hmi_sha256"] = digest(OUT/"web_hmi/server.py")
    report["preserved_files"] = preserve_inputs()
    (OUT/"verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Both scalar profiles, wire interlocks, recorded ADC trip, archive and 64 offline cases passed.")


if __name__ == "__main__":
    main()
