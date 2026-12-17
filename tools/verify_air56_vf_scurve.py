"""Exercise 1602 against 1512 on the PC. No hardware connections."""
import argparse
import json
import math
import tempfile
from pathlib import Path
from unittest.mock import patch

import verify_air56_scalar_ramp50 as scalar
import verify_air56_start_guard as guard
from prepare_air56_vf_scurve import BASE, OLD, PAIR, OUT, ELF, ROOT, HEADER, UNO, digest, fingerprint, tasks
from verify_air56_lso_timing_aspep import Firmware, TIM1
from verify_air56_vf_reference import archived_peak
from motor_identification.model import MotorParameters, MotorState, _step


def expected_mhz(tick, hz):
    """Integral of smoothstep in seconds, independent of fixed point firmware."""
    assert hz in (5, 50)
    seconds = tick / 500
    duration = hz / 2.5 + 1
    edge = min(seconds, max(0., duration - seconds))
    if edge < 1:
        f = 2.5 * (edge**3 - .5 * edge**4)
        return round(1000 * (f if seconds < 1 else hz - f))
    return round(2500 * (seconds - .5))


def motor(elf, series, long_profile):
    """Drive the same no-load model from actual medium task outputs for both images.
    The timer and power stage are ideal. Hold one midpoint duty for 8 carrier periods.
    """
    fw = Firmware(elf)
    pwm = fw.sym["PWM_Handle_M1"]
    fw.put(TIM1 + 0x2c, 5312)
    fw.put(fw.sym["air56_scalar_bias"], int(long_profile), "B")
    m = json.loads((OUT/"AIR56B2_profile.json").read_bytes())["motor"]
    plant = MotorParameters(m["Rs"], m["Rr"], m["Lls"], 1.5*m["Lms"], m["inertia"]/1e6,
                            m["friction"]/1e6, m["polesPairs"], 1.35, .01)
    state = MotorState()
    phase = 0
    peak = early_peak = early_rpm = 0.
    snapshots = []
    rpm = [0.]
    for ms, freq, inc, voltage in series:
        for _ in range(4):
            angle = ((phase + inc*4) >> 16) & 65535
            phase = (phase + inc*8) & 0xffffffff
            ab = fw.call("MCM_Rev_Park_Generic", voltage << 16, angle)
            assert fw.call("PWMC_SetPhaseVoltage", pwm, ab) == 0
            u, v, w, trigger = fw.words(TIM1 + 0x34, 4)
            assert guard.window.legal_window((u,v,w), trigger, fw.get(pwm+122,"B"))
            va = (2*u-v-w)*320/(3*5312)
            vb = (v-w)*320/(math.sqrt(3)*5312)
            for _ in range(8):
                state, a, b = _step(plant, state, va, vb, 0., 1/16000, False)
                norm = math.hypot(a,b)
                peak = max(peak, norm)
                if ms < 500:
                    early_peak = max(early_peak, norm)
                    early_rpm = max(early_rpm, abs(state.omega_m)*60/math.tau)
        rpm.append(state.omega_m*60/math.tau)
        if ms+2 in (100, 500, 1000, 2000, 3000, 5000, 20000, 21000, 22000):
            snapshots.append(dict(ms=ms+2, rpm=state.omega_m*60/math.tau, current_A=norm))
    assert peak < 1.35 and snapshots[-1]["rpm"] > (2600 if long_profile else 250)
    # Sliding 50 ms averages suppress the ideal PWM quantisation ripple.
    acceleration = [(b-a)/.05 for a,b in zip(rpm,rpm[25:])]
    jerk = [(b-a)/.05 for a,b in zip(acceleration,acceleration[25:])]
    highest = max(range(len(acceleration)),key=lambda i: abs(acceleration[i]))
    return dict(first_500ms_peak_A=early_peak, first_500ms_max_rpm=early_rpm,
                max_accel_50ms_rpm_s=abs(acceleration[highest]), max_accel_window_end_ms=2*highest+50,
                max_jerk_50ms_rpm_s2=max(map(abs,jerk)),
                vector_peak_A=peak, samples=snapshots, pwm_checks=4*len(series))


def profile(hz, smooth):
    folder, pair = (OUT, PAIR) if smooth else (BASE, OLD)
    elf = folder/"image"/ELF.name
    series = [(0, 0, 0, 0)]
    with patch.multiple(scalar, OUT=folder, ELF=elf, PAIR=pair), patch.object(guard.window, "APERTURE", 184):
        timer = scalar.ramp(hz, 5000 if hz == 5 else 22000, archived_peak if hz == 50 else None,
                            expected_mhz=expected_mhz if smooth else None,
                            observe=lambda *row: series.append(row))
        diffs = [b[1]-a[1] for a,b in zip(series,series[1:])]
        assert min(diffs) == 0 and max(diffs) == (10 if hz == 5 and not smooth else 5)
        end = (hz*200 + 500) if smooth else (500 if hz == 5 else 10000)
        assert all(row[1] == hz*1000 for row in series[end:])
        assert all(a[3] <= b[3] for a,b in zip(series,series[1:]))
        if smooth:
            assert diffs[:end] == diffs[:end][::-1]
            assert diffs[0] == diffs[end-1] == 0
            assert max(abs(b-a) for a,b in zip(diffs,diffs[1:])) <= 1
        result = dict(pair=pair, timer=timer, nominal_ramp_ms=end*2, max_mhz_step=max(diffs),
                      first_target_ms=next(row[0] for row in series if row[1]==hz*1000),
                      hz_at_ms={ms:series[ms//2][1]/1000 for ms in (100,500,1000,2000,3000)},
                      model=motor(elf, series, hz == 50))
    print(pair, hz, result["model"]["first_500ms_peak_A"], result["model"]["vector_peak_A"], flush=True)
    return result


def restart():
    """A previous run must leave no nonzero ramp state at the next START."""
    with patch.multiple(guard.tl, ELF=ELF, PAIR=PAIR), patch.multiple(scalar, ELF=ELF, PAIR=PAIR), \
            patch.object(scalar.Bench, "real_pwm_off", True, create=True):
        link = guard.tl.start_capture(at_bootstrap=True)
    fw, s = link.fw, link.s
    dirty = {"ticks": (10499,"H"), "millihz": (49999,"H"), "increment": (123456,"I"),
             "voltage": (25000,"h"), "phase": (0x1234,"I")}
    for key, (value, fmt) in dirty.items():
        fw.put(s["air56_vf_"+key],value,fmt)
    fw.put(s["hMFTaskCounterM1"],0,"H")
    fw.put(s["hBootCapDelayCounterM1"],0,"H")
    fw.call("MC_Scheduler")
    assert fw.get(link.mc+25,"B") == 4
    assert all(fw.get(s["air56_vf_"+key],fmt) == 0 for key, (_,fmt) in dirty.items())
    return list(dirty)


def compare():
    cleared = restart()
    results = {}
    for hz in (5,50):
        old = profile(hz, False)
        new = profile(hz, True)
        for key in ("first_500ms_peak_A", "max_accel_50ms_rpm_s", "max_jerk_50ms_rpm_s2"):
            assert new["model"][key] < old["model"][key], (hz, key)
        results[hz] = dict(linear=old, smooth=new)
    return dict(profiles=results, cleared_at_start=cleared, bus_V=320, load_Nm=0, measured_current=False,
                model="Calculated motor, averaged ideal 8-carrier PWM from ELF. No physical ADC or noise.")


def regression(*, allowed_extra_changes=()):
    # Run this in its own process. The legacy ELF fixtures use module-level targets.
    proof = json.loads((OUT/"prebuild.json").read_bytes())
    assert fingerprint(OUT) == proof
    assert digest(ROOT/"tools"/HEADER) == proof["Inc/"+HEADER]
    original = json.loads((BASE/"prebuild.json").read_bytes())
    assert {p for p in set(proof)|set(original) if proof.get(p) != original.get(p)} <= {
        "Inc/"+HEADER, "Src/mc_tasks.c", "Inc/air56_lso_uno.inc", "UNOQ_MOTOR/air56_live_faults.h",
        "UNOQ_MOTOR/UNOQ_MOTOR.ino", "web_hmi/server.py", "web_hmi/static/app.js", "web_hmi/static/index.html",
        *allowed_extra_changes}
    assert tasks((BASE/"Src/mc_tasks.c").read_text(encoding="utf-8")) == (OUT/"Src/mc_tasks.c").read_text(encoding="utf-8")
    assert digest(ELF) == digest(OUT/"STM32CubeIDE/Debug"/ELF.name)
    build = OUT/"build/uno"
    manifest = json.loads((build/"unoq_mcsdk_scalar.build-manifest.json").read_text(encoding="utf-8-sig"))
    assert manifest["firmware_build_id"] == PAIR[0] and manifest["rpc_schema_version"] == 3
    assert json.loads((build/"llext-check.json").read_text(encoding="utf-8-sig"))["pass"]
    assert digest(build/manifest["flash_artifact"]) == digest(OUT/"image"/UNO)
    for entry in manifest["artifacts"]:
        assert digest(build/entry["file"]) == entry["sha256"].lower()
    tests = guard.tests
    for module in (guard, guard.tl, tests, tests.live, tests.regular, tests.diag, guard.epoch, scalar):
        module.OUT, module.ELF, module.PAIR = OUT, ELF, PAIR
    for module in (guard.zero, guard.adc):
        module.ELF, module.NEW = ELF, PAIR
    guard.window.APERTURE = 184
    print("Testing UART, panel and calibration", flush=True)
    packets = tests.live.tests(OUT, candidate_sha256=digest(ELF))
    frames = guard.frames
    ref = digest(frames.ORIGINAL)
    with tempfile.TemporaryDirectory() as work:
        frames.PAIR = PAIR
        ui = frames.exercise(OUT,Path(work),True,simulated_pair=PAIR)
        frames.ui_case(OUT,Path(work))
    assert ref == digest(frames.ORIGINAL)
    print("Testing Break, ADC and archived faults", flush=True)
    clean = guard.transition(ELF,PAIR,fault=False)
    trips = [guard.transition(ELF,PAIR,delay=d,divider=i) for d in (0,1,20) for i in range(4)]
    outputs = guard.guard_matrix()
    guard.fault_updates()
    adc = guard.adc_guards()
    records = tests.replay_all()
    history = guard.history.break_only()
    slots = tests.regular.test_regular()
    stack = tests.nested(OUT,PAIR)
    assert stack["margin"] > 0 and not stack["tick_stores"]
    host = tests.live.host_suite(expected_mhz=expected_mhz)
    print("Sweeping sample windows", flush=True)
    windows = scalar.pwm_windows()
    assert windows == 115712
    return dict(packets=packets, calibration=ui, reference_sha256=ref, normal=clean,
                break_at_bootstrap=trips, output_guards=outputs, adc_guards=adc,
                software_trips=records, break_history=history, pwm_windows=windows,
                stack_fixture=stack, slots=slots, host=host)


def save(name, result):
    assert fingerprint(OUT) == json.loads((OUT/"prebuild.json").read_bytes())
    report = dict(pair=PAIR, images={p.name:digest(p) for p in (OUT/"image").iterdir() if p.is_file()},
                  pc_only=True, installed=False, hardware_commands=0, result=result)
    (OUT/name).write_text(json.dumps(report,indent=2,allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--regression", action="store_true")
    if parser.parse_args().regression:
        save("regression.json", regression())
    else:
        save("comparison.json", compare())
