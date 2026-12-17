"""Offline check of a Saleae digital.csv (D0=XP, D1=XD). No device I/O.

Single quarter turn, 17-bit effective resolution, 1:1 active electronic
gear, one step per pulse. These assumptions require separate confirmation.
"""
import argparse
import csv
import json
import math
from pathlib import Path


PULSES_PER_REV = 1 << 17
EXPECTED = PULSES_PER_REV // 4
MAX_HZ = PULSES_PER_REV * 10 / 60


def analyze(stream, sample_hz):
    if not math.isfinite(sample_hz) or sample_hz < 1_000_000:
        raise ValueError("Specify the actual capture sample rate (at least 1 MHz)")
    rows = csv.DictReader(stream)
    fields = ("Time [s]", "Channel 0", "Channel 1")
    if any((rows.fieldnames or []).count(k) != 1 for k in fields):
        raise ValueError("Expected Saleae columns: " + ", ".join(fields))
    edges = [[], []]
    prev = None
    direction_changes = 0
    for row in rows:
        t = float(row[fields[0]])
        x, d = (row[k] for k in fields[1:])
        if x not in ("0", "1") or d not in ("0", "1") or not math.isfinite(t):
            raise ValueError("Invalid digital sample")
        if prev is None:
            first = (t, x)
        else:
            if t <= prev[0]:
                raise ValueError("Capture timestamps must increase")
            if x != prev[1]:
                edges[int(x)].append(t)
            direction_changes += d != prev[2]
        prev = (t, x, d)
    if prev is None:
        raise ValueError("No samples")
    periods = [b - a for ts in edges for a, b in zip(ts, ts[1:])]
    faults = []
    if any(len(ts) != EXPECTED for ts in edges):
        faults.append("pulse_count")
    if direction_changes:
        faults.append("direction_change")
    if periods and min(periods) + 1 / sample_hz < 1 / MAX_HZ:
        faults.append("short_period")
    transitions = edges[0] + edges[1]
    if transitions and (min(transitions) - first[0] < .01 or
                        prev[0] - max(transitions) < .01 or first[1] != prev[1]):
        faults.append("incomplete_or_no_idle_margin")
    return dict(expected_pulses=EXPECTED, rising=len(edges[1]), falling=len(edges[0]),
                direction_changes=direction_changes, direction_end=int(prev[2]),
                peak_hz=1 / min(periods) if periods else None,
                nominal_limit_hz=MAX_HZ, faults=faults, waveform_matches=not faults)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--sample-hz", required=True, type=float)
    args = parser.parse_args()
    with args.csv.open(encoding="utf-8-sig", newline="") as stream:
        result = analyze(stream, args.sample_hz)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["waveform_matches"] else 1)
