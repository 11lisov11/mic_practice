"""PC-only shadow observer and two-axis PI handoff experiment using release 2346."""

import argparse
import csv
import cmath
import json
import math
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path

from read_air56_lso_capture import AMP
from verify_air56_lso_timing_aspep import Firmware

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from motor_identification.model import MotorParameters, MotorState, _step  # noqa: E402

BENCH = ROOT / "artifacts/live_bench_20261123"
STAGE = BENCH / "air56_start_quadrature"
ELF = STAGE / "image/ACIM-AIR56B2-LSO_FOC.elf"
VF = BENCH / "vf_2328_5hz_20261127_134054_780844/capture"
RATE = 16000
BUS = 320
VOLT = BUS / (math.sqrt(3) * 32767)


def signed(x):
    return ((x + 32768) % 65536) - 32768


def pair(q, d):
    return (q & 65535) | ((d & 65535) << 16)


def regulator(fw, axis, error, target=None):
    handle = fw.sym["PID" + axis + "Handle_M1"]
    if target is not None:
        kp = signed(fw.call("PID_GetKP", handle))
        ki = signed(fw.call("PID_GetKI", handle))
        kp_shift = fw.call("PID_GetKPDivisorPOW2", handle)
        ki_shift = fw.call("PID_GetKIDivisorPOW2", handle)
        # The MCSDK PI integrates the present error before it returns its output.
        initial = ((target - ((kp * error) >> kp_shift)) << ki_shift) - ki * error
        fw.call("PID_SetIntegralTerm", handle, initial & 0xFFFFFFFF)
    return signed(fw.call("PI_Controller", handle, error & 0xFFFFFFFF))


def check_pi():
    fw = Firmware(ELF)
    cases = 0
    max_ab_error = 0
    for angle in range(0, 65536, 1024):
        last_ab = fw.call("MCM_Rev_Park_Generic", pair(0, round(15 / VOLT)), angle)
        for lag in (0, 4096, 16384, 32768, 61440):
            observed = (angle - lag) & 65535
            target = fw.call("MCM_Park_Generic", last_ab, observed)
            for error in (-420, 0, 420):
                out = []
                for axis, e, v in (
                    ("Iq", -error, signed(target)),
                    ("Id", error, signed(target >> 16)),
                ):
                    fw.call("PID_HandleInit", fw.sym["PID" + axis + "Handle_M1"])
                    out.append(regulator(fw, axis, e, v))
                    assert out[-1] == v
                resumed = fw.call("MCM_Rev_Park_Generic", pair(*out), observed)
                max_ab_error = max(
                    max_ab_error,
                    abs(signed(resumed) - signed(last_ab)),
                    abs(signed(resumed >> 16) - signed(last_ab >> 16)),
                )
                cases += 1
    assert max_ab_error <= 5
    return dict(cases=cases, max_ab_component_error_counts=max_ab_error)


def scalar_fundamental():
    """Demodulate the measured phase currents over whole 5 Hz electrical cycles."""
    with (VF / "currents_dwt.csv").open() as f:
        samples = [
            (
                float(r["time_ms"]) * 0.001,
                complex(
                    float(r["ia_A"]),
                    (float(r["ib_A"]) - float(r["ic_A"])) / math.sqrt(3),
                ),
            )
            for r in csv.DictReader(f)
        ]
    turns = []
    for turn in range(18):
        lo = 1.2 + turn * 0.2
        window = [(t, i) for t, i in samples if lo <= t < lo + 0.2]
        if len(window) != 20:
            raise ValueError("Incomplete electrical cycle in archived telemetry")
        synchronous = sum(
            i * cmath.exp(-1j * math.tau * 5 * t) for t, i in window
        ) / len(window)
        turns.append(abs(synchronous))
    return dict(
        cycles=len(turns),
        median_peak_A=statistics.median(turns),
        min_peak_A=min(turns),
        max_peak_A=max(turns),
    )


def bench_comparison():
    foc = BENCH / "foc_2346_5hz_20261129_183056_255980/capture"
    for capture in (VF, foc):
        raw_digest = sha256((capture / "capture.bin").read_bytes()).hexdigest()
        assert raw_digest == json.loads((capture / "report.json").read_text())["sha256"]
    mag = json.loads((foc / "start_diagnostic.json").read_text())["magnetization"]
    checks = BENCH / "static_shunt_check/session_20261129_205846_612437"
    v = json.loads((checks / "applied_210318_062673/meter_comparison.json").read_text())
    w = json.loads(
        (checks / "W_applied_211356_785775/meter_comparison.json").read_text()
    )
    return dict(
        foc_command_A=mag["id_counts"]["reference"] * AMP,
        foc_last_id_A=mag["id_counts"]["last"] * AMP,
        static_ratio_V=[x / v["measured_FNIRSI_A"] for x in v["phase_V_adc_A"]],
        static_ratio_W=w["injection_A"][3] / w["FNIRSI_A"],
    )


def experiment(case, *, ramp_to_50=False):
    if ramp_to_50 and case not in ("handoff_model", "handoff_loss_2V"):
        raise ValueError("The speed ramp requires a closed-loop plant")
    m = json.loads((STAGE / "AIR56B2_profile.json").read_text())["motor"]
    plant = MotorParameters(
        m["Rs"],
        m["Rr"],
        m["Lls"],
        1.5 * m["Lms"],
        m["inertia"] / 1e6,
        m["friction"] / 1e6,
        m["polesPairs"],
        1.35,
        0.01,
    )
    state = MotorState()
    with (VF / "currents_dwt.csv").open() as f:
        rows = [
            (
                float(r["time_ms"]) / 1000,
                float(r["ia_A"]),
                (float(r["ib_A"]) - float(r["ic_A"])) / math.sqrt(3),
            )
            for r in csv.DictReader(f)
        ]
    archived = case.startswith("archive")
    closed_loop = case.startswith("handoff_")
    locked = case in ("locked", "handoff_locked")
    row = 0
    fw = Firmware(ELF)
    lso, foc, bus = (
        fw.sym[n] for n in ("ACIM_LSO_Component_M1", "FOCVars", "BusVoltageSensor_M1")
    )
    fw.put(lso + 36, foc)
    fw.put(bus + 6, math.ceil(BUS * 65536 / 416), "H")
    fw.call("ACIM_LSO_Init", lso, bus)
    fw.call("ACIM_LSO_Clear", lso)
    for axis in ("Iq", "Id"):
        fw.call("PID_HandleInit", fw.sym["PID" + axis + "Handle_M1"])
    speed_pid = fw.sym["PIDSpeedHandle_M1"]
    fw.call("PID_HandleInit", speed_pid)
    phase = 0
    ia = ibeta = 0.0
    stats = []
    consecutive = longest = 0
    first_eligible = None
    switched = False
    first_step_V = None
    qref = 0
    peak_a = 0.0
    peak_plant_a = 0.0
    reactive = expected = 0.0
    turn_samples = 0
    turn_ok = False
    min_rpm = max_rpm = None
    im = 843 * AMP
    ls = m["Lls"] + 1.5 * m["Lms"]
    # Nameplate/model no-load sinusoidal phase peak at 5 Hz for rated Im.
    nominal = im * math.hypot(m["Rs"], math.tau * 5 * ls) if closed_loop else 15.0
    previous_voltage = (0.0, 0.0)
    duration = rows[-1][0] if archived else (12.0 if ramp_to_50 else 5.0)
    demand = 50  # MCSDK speed units, 0.1 Hz
    voltage_limited = 0
    for tick in range(1, int(duration * RATE) + 1):
        t = tick / RATE
        # Unlogged first UPDATE relative to START: one 2-ms ramp step uncertainty.
        active_ms = max(0.0, (t - 0.015) * 1000)
        mhz = min(5000, 10 * int(active_ms / 2))
        phase = (phase + (mhz * 67109) // 250) & 0xFFFFFFFF
        theta = (phase >> 16) * math.tau / 65536
        amplitude = nominal * mhz / 5000
        va, vb = amplitude * math.sin(theta), -amplitude * math.cos(theta)
        if archived:
            while row + 1 < len(rows) and rows[row + 1][0] < t:
                row += 1
            t0, a0, b0 = rows[row]
            t1, a1, b1 = rows[min(row + 1, len(rows) - 1)]
            w = max(0.0, min(1.0, (t - t0) / (t1 - t0))) if t1 > t0 else 0.0
            ia, ibeta = (
                (a0 + w * (a1 - a0), b0 + w * (b1 - b0))
                if t >= rows[0][0]
                else (0.0, 0.0)
            )
            if case == "archive_delayed_voltage":
                # One telemetry interval of phase uncertainty, at the plateau.
                delta = math.tau * (mhz / 1000) * 0.010
                va, vb = (
                    amplitude * math.sin(theta - delta),
                    -amplitude * math.cos(theta - delta),
                )
        elif case == "handoff_gain_0p1":
            ia *= 0.1
            ibeta *= 0.1
        # Vendor Park uses beta_ST = -beta_physical. Feed the last applied voltage
        # and the current in the observer's own frame, never in the V/f frame.
        ang = fw.get(lso + 80, "h") * math.tau / 65536
        c, s = math.cos(ang), math.sin(ang)
        iq, id_ = ia * c + ibeta * s, ia * s - ibeta * c
        last_a, last_b = previous_voltage
        vq, vd = last_a * c + last_b * s, last_a * s - last_b * c
        fw.put(foc + 8, pair(round(iq / AMP), round(id_ / AMP)))
        fw.call(
            "ACIM_LSO_CalcAngleVoltage", lso, pair(round(vq / VOLT), round(vd / VOLT))
        )
        peak_a = max(peak_a, math.hypot(ia, ibeta))
        if peak_a > 2252 * AMP:
            return dict(
                trip="current", trip_s=t, peak_a=peak_a, first_eligible_s=first_eligible
            )
        if closed_loop and first_eligible is not None:
            if ramp_to_50:
                # Qualify the transfer at 5 Hz, then ramp by 5 Hz/s after one second.
                demand = min(500, 50 + int(50 * max(0, t - first_eligible - 1)))
            # The last and first commands are compared in stationary coordinates
            # using the *same* orientation and sample at the actual ownership switch.
            angle = fw.get(lso + 80, "h") * math.tau / 65536
            c, s = math.cos(angle), math.sin(angle)
            iq, id_ = ia * c + ibeta * s, ia * s - ibeta * c
            speed = int(fw.get(lso + 84, "f") * 10 / math.tau)
            if not switched:
                qref = max(0, round(iq / AMP))
                # Initialize the speed PI for the existing torque current demand.
                speed_error = demand - speed
                kp = signed(fw.call("PID_GetKP", speed_pid))
                ki = signed(fw.call("PID_GetKI", speed_pid))
                pk = fw.call("PID_GetKPDivisorPOW2", speed_pid)
                ik = fw.call("PID_GetKIDivisorPOW2", speed_pid)
                seed = ((qref - ((kp * speed_error) >> pk)) << ik) - ki * speed_error
                fw.call("PID_SetIntegralTerm", speed_pid, seed & 0xFFFFFFFF)
            if not switched or tick % 32 == 0:
                qref = max(
                    0,
                    min(
                        2801,
                        signed(
                            fw.call(
                                "PI_Controller", speed_pid, (demand - speed) & 0xFFFFFFFF
                            )
                        ),
                    ),
                )
            vq = (
                regulator(
                    fw,
                    "Iq",
                    qref - round(iq / AMP),
                    None if switched else round((last_a * c + last_b * s) / VOLT),
                )
                * VOLT
            )
            vd = (
                regulator(
                    fw,
                    "Id",
                    843 - round(id_ / AMP),
                    None if switched else round((last_a * s - last_b * c) / VOLT),
                )
                * VOLT
            )
            if ramp_to_50:
                requested = pair(round(vq / VOLT), round(vd / VOLT))
                limited = fw.call("Circle_Limitation", fw.sym["CircleLimitationM1"], requested)
                voltage_limited += requested != limited
                vq, vd = signed(limited) * VOLT, signed(limited >> 16) * VOLT
            va, vb = vq * c + vd * s, vq * s - vd * c
            if not switched:
                first_step_V = math.hypot(va - last_a, vb - last_b)
                switched = True
        previous_voltage = (va, vb)
        if not archived:
            if case == "handoff_loss_2V":
                currents = (
                    ia,
                    (-ia + math.sqrt(3) * ibeta) / 2,
                    (-ia - math.sqrt(3) * ibeta) / 2,
                )
                losses = [2 * max(-1.0, min(1.0, i / 0.035)) for i in currents]
                va -= (2 * losses[0] - losses[1] - losses[2]) / 3
                vb -= (losses[1] - losses[2]) / math.sqrt(3)
            state, ia, ibeta = _step(plant, state, va, vb, 0.0, 1 / RATE, locked)
            peak_plant_a = max(peak_plant_a, math.hypot(ia, ibeta))
            if switched and t >= 3.0:
                rpm = state.omega_m * 60 / math.tau
                min_rpm = rpm if min_rpm is None else min(rpm, min_rpm)
                max_rpm = rpm if max_rpm is None else max(rpm, max_rpm)
        if tick % 32:
            continue
        flux = fw.get(lso + 68, "f")
        field = fw.get(lso + 72, "f") / math.tau
        rotor = fw.get(lso + 84, "f") / math.tau
        if not all(map(math.isfinite, (flux, field, rotor))):
            return dict(first_eligible_s=first_eligible, invalid_at_s=t)
        # PC admission checks. No emulation of target IRQ latency or power stage.
        low, high = 590 * AMP, 1095 * AMP
        if mhz == 5000:
            # One applied electrical revolution, as in the 2346 reactive-power check.
            reactive += vq * id_ - vd * iq
            expected += math.tau * field * ls * (id_**2 + iq**2)
            turn_samples += 1
            if turn_samples == 100:
                turn_ok = expected > 0 and reactive / expected >= 2 / 3
                reactive = expected = 0.0
                turn_samples = 0
        eligible = (
            mhz == 5000
            and turn_ok
            and low <= id_ <= high
            and low <= flux <= high
            and abs(field - 5) <= 0.75
            and 0 < rotor <= 5.75
            and abs(rotor - field) <= 0.75
        )
        consecutive = consecutive + 1 if eligible else 0
        longest = max(longest, consecutive)
        if consecutive >= 100 and first_eligible is None:
            first_eligible = t
        if t >= 1.2:
            stats.append((flux, field, rotor, id_))
    medians = [statistics.median(col) for col in zip(*stats)]
    return dict(
        first_eligible_s=first_eligible,
        max_consecutive_ms=longest * 2,
        peak_A=peak_a,
        vf_peak_V=nominal,
        first_voltage_step_V=first_step_V,
        peak_plant_A=None if archived else peak_plant_a,
        plant_rpm_from_3s=[min_rpm, max_rpm] if switched else None,
        median_flux_equivalent_A=medians[0],
        median_field_hz=medians[1],
        median_rotor_hz=medians[2],
        median_id_A=medians[3],
        final_plant_rpm=None if archived else state.omega_m * 60 / math.tau,
        final_command_Hz=demand / 10,
        voltage_limited_carriers=voltage_limited,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--ramp-50", choices=("handoff_model", "handoff_loss_2V"),
                        help="PC only: test the ramp after a qualified 5 Hz transfer")
    args = parser.parse_args()
    if args.ramp_50:
        STAGE = BENCH / "air56_capture_ack"
        ELF = STAGE / "image/ACIM-AIR56B2-LSO_FOC.elf"
        ramp = experiment(args.ramp_50, ramp_to_50=True)
        print(json.dumps(ramp, indent=2, allow_nan=False))
        if args.output:
            args.output.write_text(json.dumps(ramp, indent=2, allow_nan=False))
        raise SystemExit(0 if ramp.get("final_command_Hz") == 50 and
                         2850 <= ramp["final_plant_rpm"] <= 3150 and ramp["peak_A"] < 1.35 else 1)
    cases = [
        "ideal",
        "locked",
        "archive",
        "archive_delayed_voltage",
        "handoff_model",
        "handoff_locked",
        "handoff_gain_0p1",
        "handoff_loss_2V",
    ]
    with ProcessPoolExecutor(max_workers=len(cases)) as pool:
        jobs = {name: pool.submit(experiment, name) for name in cases}
        report = {
            "pi": check_pi(),
            "scalar_fundamental": scalar_fundamental(),
            "bench": bench_comparison(),
            "cases": {name: job.result() for name, job in jobs.items()},
        }
    for name in ("handoff_model", "handoff_loss_2V"):
        trial = report["cases"][name]
        assert (
            0 < trial["first_eligible_s"] < 3 and trial["first_voltage_step_V"] < VOLT
        )
        assert trial["peak_A"] < 2252 * AMP and all(
            285 <= v <= 315 for v in trial["plant_rpm_from_3s"]
        )
    for case in (
        "handoff_locked",
        "handoff_gain_0p1",
        "archive",
        "archive_delayed_voltage",
    ):
        assert report["cases"][case]["first_eligible_s"] is None, case
    report["scope"] = (
        "PC only, no writes or starts. Release 2346 ARM observer and PI kernels with host "
        "handoff logic. Model feedback only in handoff cases. Archived raw telemetry contains "
        "one instantaneous current sample per ~10 ms, no applied terminal voltage. Archive "
        "cases interpolate currents and reconstruct commanded voltage; no closed-loop "
        "counterfactual on measured data. No verification of target execution time."
    )
    result = json.dumps(report, indent=2, allow_nan=False)
    print(result)
    if args.output:
        args.output.write_text(result + "\n", encoding="utf-8")
