"""Generate individual DrufelCNC speed trials for the uncoupled T3D motor."""
import argparse
import json
import math
from pathlib import Path


def build_stages(rpms, *, rpm_limit, pulse_limit_hz, pulses_per_rev, pulses_per_mm,
                 axis_max_mm_min, acceleration_mm_s2, hold_s):
    numbers = (rpm_limit, pulse_limit_hz, pulses_per_rev, pulses_per_mm,
               axis_max_mm_min, acceleration_mm_s2, hold_s, *rpms)
    if not rpms or not all(math.isfinite(value) and value > 0 for value in numbers):
        raise ValueError("Speeds, calibration, hardware limits and hold time must be positive and finite")
    if any(a >= b for a, b in zip(rpms, rpms[1:])):
        raise ValueError("Speed stages must be strictly increasing")

    stages = []
    for rpm in rpms:
        if rpm > rpm_limit:
            raise ValueError(f"{rpm:g} rpm exceeds the confirmed limit of {rpm_limit:g} rpm")
        pulse_hz = rpm * pulses_per_rev / 60
        if pulse_hz > pulse_limit_hz:
            raise ValueError(f"{rpm:g} rpm requires {pulse_hz:g} Hz above the controller limit")

        # Round feed down so the serialized G-code stays within the requested speed.
        feed = math.floor(rpm * pulses_per_rev / pulses_per_mm * 1000) / 1000
        if not 0 < feed <= axis_max_mm_min:
            raise ValueError(f"{rpm:g} rpm requires a feed outside the configured X speed range")
        velocity = feed / 60
        travel = velocity * (hold_s + velocity / acceleration_mm_s2)
        if not math.isfinite(travel) or not 1 <= travel * pulses_per_mm < 2**31 - 1:
            raise ValueError("Stage travel falls outside the supported pulse range")
        travel = math.ceil(travel * 1_000_000) / 1_000_000
        stages.append({
            "requested_rpm": rpm,
            "planned_rpm": feed * pulses_per_mm / pulses_per_rev,
            "feed_mm_min": feed,
            "travel_mm": travel,
            "pulse_hz": velocity * pulses_per_mm,
            "planned_hold_s": hold_s,
            "ideal_motion_s": hold_s + 2 * velocity / acceleration_mm_s2,
        })
    return stages


def write_plan(out, stages):
    out.mkdir(parents=True, exist_ok=False)
    for index, stage in enumerate(stages, start=1):
        name = f"stage_{index:02d}.nc"
        stage["file"] = name
        move = f"G01 X{stage['travel_mm']:.6f} F{stage['feed_mm_min']:.3f}"
        (out / name).write_text(
            "\n".join(("G21", "G91", "M09", "M08", "G04 P500", move,
                       "G04 P500", "M09", "G90", "")),
            encoding="ascii",
        )
    (out / "plan.json").write_text(json.dumps(stages, indent=2, allow_nan=False) + "\n",
                                  encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rpm", nargs="+", type=float, required=True)
    parser.add_argument("--rpm-limit", type=float, required=True)
    parser.add_argument("--pulse-limit-hz", type=float, required=True)
    parser.add_argument("--pulses-per-rev", type=float, required=True)
    parser.add_argument("--pulses-per-mm", type=float, required=True)
    parser.add_argument("--axis-max-mm-min", type=float, required=True)
    parser.add_argument("--acceleration-mm-s2", type=float, required=True)
    parser.add_argument("--hold-s", type=float, default=2.0)
    args = vars(parser.parse_args())
    out = args.pop("out")
    rpms = args.pop("rpm")
    try:
        stages = build_stages(rpms, **args)
        write_plan(out, stages)
    except (ValueError, OverflowError, OSError) as exc:
        parser.error(str(exc))
    print(out / "plan.json")


if __name__ == "__main__":
    main()
