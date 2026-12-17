"""Verify the restored V/f curve and wider ADC aperture before a bench trial."""
import json
import math
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE

import verify_air56_dual_v_adc as dual
import verify_air56_lso_adc_window as current_window
import verify_air56_regular_adc_slot as regular
import verify_air56_scalar_ramp50 as scalar
import verify_air56_trip_history as history
from prepare_air56_scalar_ramp50 import ROOT, digest
from prepare_air56_vf_reference import BASE, OUT, PAIR, REFERENCE
from verify_air56_adc_epoch import fixture
from verify_air56_lso_timing_aspep import Firmware, TIM1

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"


def archived_peak(millihz):
    slope = math.tau * .5717009
    hz = millihz / 1000
    fraction = min(hz / 10, 1)
    return slope * hz + 8 * (20 - 5 * slope) * fraction * (1 - fraction)**2


def early_capture_gate():
    link = fixture(ELF, PAIR)
    fw, s = link.fw, link.s

    def switch_on(cpu, address, size, user_data):
        fw.put(TIM1 + 0x44, fw.get(TIM1 + 0x44) | 0x8000)
        link.stub(cpu, address, size, "Register fixture")

    entry = s["R3_2_SwitchOnPWM"] & ~1
    fw.cpu.hook_add(UC_HOOK_CODE, switch_on, begin=entry, end=entry)
    fw.put(link.mc + 25, 16, "B")
    fw.call("TSK_MediumFrequencyTaskM1")
    fw.put(s["air56_long_scalar"], 1, "B")
    fw.put(s["air56_vf_millihz"], 250, "H")
    fw.put(s["air56_vf_voltage"], 0, "h")
    pwm = s["PWM_Handle_M1"]
    for offset in (0x88, 0x8c, 0x90, 0xa4):
        fw.put(pwm + offset, 33000)
    fw.call("TSK_HighFrequencyTask")
    assert fw.get(TIM1 + 0x44) & 0x8000
    flag = "air56_current_probe_requested" if "air56_current_probe_requested" in s else "air56_v_probe_requested"
    assert fw.get(s[flag], "B")


def main():
    scalar.ELF, scalar.OUT, scalar.PAIR = ELF, OUT, PAIR
    regular.ELF, regular.PAIR = ELF, PAIR
    dual.ELF, dual.PAIR = ELF, PAIR
    current_window.APERTURE = 184
    routes = dual.verify_routing_and_trip()
    early_capture_gate()
    with tempfile.TemporaryDirectory() as folder:
        assert dual.verify_archive(Path(folder))
    scalar.interlocks()
    short = scalar.ramp(5, 5000)
    long = scalar.ramp(50, 22000, archived_peak)
    assert scalar.web_admission() and regular.check_safety_timeout()
    windows = scalar.pwm_windows()
    model = scalar.nominal_motor(archived_peak)
    stack = history.nested(OUT, PAIR)
    assert stack["margin"] > 0 and not stack["tick_stores"]
    steps, lso = Firmware(ELF).off_dwt_fixture()
    assert len(steps) == len(lso) == 64
    assert digest(BASE / "Inc/air56_st_lso_limits.h") == digest(OUT / "Inc/air56_st_lso_limits.h")
    saved = json.loads((BASE / "preserved_inputs_sha256.json").read_text())
    paths = [BASE / "hardware_install_r1", ROOT / "artifacts/air56_vf_reference_2509_2510",
             REFERENCE / "coverage_rms_result_r1"]
    for pattern in ("vf_dual_v_*", "one_clear_*"):
        paths.extend(BASE.glob(pattern))
    for path in paths:
        for file in path.rglob("*"):
            if file.is_file():
                saved[file.relative_to(ROOT).as_posix()] = digest(file)
    for name, value in saved.items():
        assert digest(ROOT / name) == value, name
    (OUT / "preserved_inputs_sha256.json").write_text(json.dumps(saved, indent=2) + "\n")
    report = dict(passed=True, pair=PAIR, hardware_commands=0, hardware_tests=False,
                  DWT_limit=4000, ADC_age_limit_us=2000, current_limit_A=1.35,
                  reference_pair=[2026102509, 2026102510], ADC_sample_cycles=24.5,
                  short_Vf=short, long_Vf=long, nominal_model=model, pwm_window_cases=windows,
                  early_comparison_gate_hz=.25, injected_irq_trips=len(routes), archive_verified=True,
                  nested=stack, fixture_cases=len(steps), fixture_instruction_max=max(steps),
                  preserved_files=len(saved),
                  images_sha256={f.name: digest(f) for f in (OUT / "image").iterdir()},
                  web_hmi_sha256=digest(OUT / "web_hmi/server.py"))
    (OUT / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
