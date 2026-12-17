"""Cross-check current reconstruction and the last V/f duty changes in offline archives."""
import hashlib
import json
import math
import zipfile

from air56_capture_archive import decode_trip_history
from air56_trip_timing import analyze_history, replay_offsets
from audit_air56_powered_captures import ROOT, check, inspect_run
from read_air56_lso_capture import AMP, page_data


def evaluate(row, offsets):
    measured = {}
    for channel in ("adc1", "adc2"):
        phase = row[channel + "_phase"]
        measured[phase] = offsets["UVW".index(phase)] - row[channel]
    missing, = set("UVW") - measured.keys()
    measured[missing] = -sum(measured.values())
    counts = [measured[key] for key in "UVW"]
    check(counts[:2] == [row["ia"], row["ib"]], "Current reconstruction")
    # Equivalent balanced three-phase norm. Calculate without a Clarke transform.
    twice_energy = 2 * sum(value * value for value in counts)
    phases = [phase for phase in "UVW" if abs(measured[phase]) > 2252]
    return dict(phase_counts=counts, reconstructed=missing,
                max_phase_nominal_A=max(map(abs, counts))*AMP,
                vector_nominal_A=math.sqrt(twice_energy/3)*AMP,
                phase_flags=phases, vector_flag=twice_energy > 3*2252**2)


def line_step(a, b):
    # Subtract the common duty component. Only programmed compare registers are known.
    steps = [b[k]-a[k] for k in ("ccr_u", "ccr_v", "ccr_w")]
    return max(steps)-min(steps)


def analyze(bundle, run):
    epoch = json.loads((bundle.parent/"archive_receipt.json").read_bytes())["start_ms"]
    with zipfile.ZipFile(bundle) as z:
        packets = {n:z.read(n) for n in z.namelist() if n.startswith("page_")}
    check(hashlib.sha256(bundle.read_bytes()).hexdigest() == run["archive_sha256"], "Source changed")
    pages = {i:page_data(packets[f"page_{i:03}.bin"], i, epoch & 65535)[1] for i in range(293,309)}
    trip, rows = decode_trip_history(packets, pages, epoch)
    arr = trip["timer_at_fault_handler"]["arr"]
    check(analyze_history(rows, arr)["state"] == "comparable", "Inconsistent history")
    offsets = replay_offsets(run["native"], trip, rows)
    readings = [evaluate(row, offsets) for row in rows]
    final = readings[-1]
    check(not any(r["phase_flags"] or r["vector_flag"] for r in readings[:-1]), "Premature trip")
    check(final["phase_flags"] == run["threshold_crossings"] and
          final["vector_flag"] == run["vector_trip"] and
          (final["phase_flags"] or final["vector_flag"]), "Trip flags disagree")
    steps = [line_step(a,b) for a,b in zip(rows,rows[1:])]
    return dict(native=run["native"], sha256=run["archive_sha256"], bif=run["bif_at_trip"],
                channels=trip["adc_phases"], frames=len(readings),
                previous_peak_vector_nominal_A=max(r["vector_nominal_A"] for r in readings[:-1]),
                final=final, line_steps_ticks=steps, prior_max=max(steps[:-1]),
                final_step=steps[-1], final_step_larger_than_prior=steps[-1]>max(steps[:-1]))


def main():
    check(__debug__, "Validation required")
    files = sorted((ROOT/"artifacts").glob("*/vf*2026121[23]_*/capture/capture_pages.zip"))
    results = [analyze(path, run) for path in files if (run:=inspect_run(path))["software_trip"]]
    check(len(files)==11 and len(results)==7, "Missing December records")
    print(json.dumps(dict(hardware_commands=0, measured_switch_edges=False, physical_cause_confirmed=False,
                          results=sorted(results, key=lambda x:x["native"])), indent=2))


if __name__ == "__main__":
    main()
