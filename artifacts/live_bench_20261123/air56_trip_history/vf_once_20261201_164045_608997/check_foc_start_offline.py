"""Compare saved FOC current windows, isolated gate logic, and the compiled START path."""
import bisect
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np

here = Path(__file__).resolve().parent
stage = here.parent
bench = stage.parent
root = next(p for p in bench.parents if (p / "tools/read_air56_lso_capture.py").exists())
sys.path.insert(0, str(root / "tools"))
import verify_air56_trip_history as h
from verify_air56_adc_zero import polarize
from read_air56_lso_capture import AMP, decode

run = bench / "foc_2346_5hz_20261129_183056_255980"
scope = bench / "pwm2346_pins_20261129_214029/scope_220804_457993"
header, rows = decode((run / "capture/capture.bin").read_bytes())
measured = json.loads((run / "capture/start_windows.json").read_text())
assert header["sha256"] == json.loads((run / "capture/report.json").read_text())["sha256"]
bus = json.loads((run / "winding_voltage_2346.json").read_text())["bus_sample_during_pwm_V"]

def logic_window(t, pins, start, end):
    duration = np.maximum(0, np.minimum(t[1:], end) - np.maximum(t[:-1], start))
    assert abs(sum(duration) - (end - start)) < 1e-8
    on = duration @ pins[:-1] / (end - start)
    active = pins[:-1][duration > 0]
    assert not np.any(active[:, ::2] * active[:, 1::2])
    # If both switches are off, allow each pole to be anywhere between rails.
    # Assumes ideal devices following the isolated logic; does not measure IPM voltage.
    return dict(high_duty=on[::2].tolist(), low_duty=on[1::2].tolist(),
                nominal_WV_from_high_duty_V=bus * (on[4] - on[2]),
                ideal_WV_range_V=[bus * (on[4] + on[3] - 1), bus * (1 - on[5] - on[2])])

digital = np.loadtxt(scope / "digital.csv", delimiter=",", skiprows=1)
t, pins = digital[:, 0], digital[:, 1:7]
origin = t[np.flatnonzero(pins.any(axis=1))[0]]
logic = {label: logic_window(t, pins, origin + start, origin + start + .05)
         for label, start in (("centered", .025), ("alternating", .155))}

ends = [(row[0] - rows[0][0]) / 170000 + 10 for row in rows]
def held_current(tick):
    row = rows[min(bisect.bisect_left(ends, tick / 16), len(rows) - 1)]
    a, b = row[1:3]
    return a * AMP, b * AMP, (-a - b) * AMP

def simulation(feedback):
    voltages, checkpoints = [], []
    def inverter(compare, currents, vdc):
        u, v, w = [n * vdc / 5312 for n in compare]
        voltages.append(((2*u-v-w)/3, (v-w)/math.sqrt(3)))
        return u, v, w
    def observe(link, ms):
        fw = link.fw
        checkpoints.append(dict(ms=ms, id_A=fw.get(link.s["FOCVars"]+10, "h")*AMP,
                                startup_filtered_id_A=fw.get(link.s["air56_stationary_id"], "f")*AMP,
                                state=fw.get(link.mc+25, "B")))
    h.adc.startup.NEW = h.PAIR
    warning = None
    try:
        h.adc.model_from_timer(h.ELF, stage, bus=bus, algorithm=2, caps=3,
            duration_ms=round(ends[-1]), expect_run=None, expected_fault=None,
            startup_limit_V=26, use_adc_irq=True, prepare_feedback=polarize,
            sample_currents=feedback, observe_command=observe,
            inverter_poles=inverter, inverter_substeps=1)
    except AssertionError as exc:
        if not exc.args or not isinstance(exc.args[0], float) or not voltages:
            raise
        peak = max(math.hypot(*v) for v in voltages)
        if peak <= 26 or not math.isclose(peak, exc.args[0]):
            raise
        warning = "Original PC single-carrier voltage assertion exceeded"
    v = np.asarray(voltages)
    start_count = next((p["ms"]*16 for p in checkpoints if p["state"] == 6), len(v))
    v = v[:start_count]
    averages = (v[:-3] + v[1:-2] + v[2:-1] + v[3:]) / 4
    return dict(warning=warning, peak_single_carrier_V=float(np.linalg.norm(v, axis=1).max()),
                peak_four_carrier_average_V=float(np.linalg.norm(averages, axis=1).max()),
                checkpoints=checkpoints)

result = dict(firmware_sha256=hashlib.sha256(h.ELF.read_bytes()).hexdigest(),
    capture_sha256=header["sha256"], bus_V=bus, measured=measured, isolated_logic=logic,
    nominal_model=simulation(None), window_feedback_replay=simulation(held_current),
    interpretation="Gates are from a separate unpowered test. Replay holds the last signed sample of each window. Timing origin assumes a 10 ms first window. Simulated pole voltages are ideal.")
target = here / "foc_start_voltage_comparison.json"
target.write_text(json.dumps(result, indent=2))
for label in ("nominal_model", "window_feedback_replay"):
    case = result[label]
    print(label, {k:v for k,v in case.items() if k != "checkpoints"},
          "first sampled Id above bench window max",
          next((p for p in case["checkpoints"] if p["id_A"] > measured["max_id_A"]), None))
print(logic)
