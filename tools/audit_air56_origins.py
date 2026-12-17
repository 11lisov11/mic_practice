"""Cross-check raw idle and powered captures from December 2026. No hardware access."""
import hashlib
import json
import statistics
import zipfile

from air56_capture_archive import decode_trip_history
from air56_event_review import PWM_TOP, read_archive
from air56_trip_timing import analyze_history
from audit_air56_idle_noise import read_series
from audit_air56_powered_captures import ROOT, check, inspect_run
from compare_idle_adc_noise import load

DATA = ROOT / "artifacts"


def idle_components(pairs):
    """SWD samples are sparse. Use deviations from channel medians, never derivatives."""
    a, b = map(statistics.median, zip(*pairs))
    offsets = [((x-a)/16, (y-b)/16) for x, y in pairs]
    large = [(x, y) for x, y in offsets if abs(x+y) > 64]
    return dict(pairs=len(pairs), median_left_aligned=[a,b],
                max_abs_difference=max(abs(x-y) for x, y in offsets),
                abs_sum_over_64=len(large), same_sign=sum(x*y > 0 for x, y in large),
                max_abs_difference_in_subset=max((abs(x-y) for x, y in large), default=None))


def idle():
    from verify_air56_lso_timing_aspep import Firmware
    from verify_air56_sd_edges import ELF
    path = DATA / "air56_break_adc_review"
    binary = ELF.with_suffix(".bin").read_bytes()
    symbols = Firmware(ELF).sym
    imagesha = hashlib.sha256(binary).hexdigest()
    result = {}
    for filename in ("idle_noise_replay.json", "swd_rates.json"):
        for record in json.loads((path/filename).read_bytes()):
            name = record["series"]
            pairs, digest, _ = read_series(path/name, binary, symbols)
            check(record["image_sha256"] == imagesha and record["series_sha256"] == digest
                  and name not in result, "Unexpected idle source")
            result[name] = dict(sha256=digest, **idle_components(pairs))
    check(sum(v["pairs"] for v in result.values()) == 49344, "Incomplete sparse captures")
    return dict(image_sha256=imagesha, series=result)


def older():
    base = DATA / "live_bench_20261029/adc_noise_rpc_fix_r1"
    records = [load(base/n) for n in ("idle_noise_hardware_r1", "idle_noise_15v_off_r1")]
    a, b = records
    check(a["sha256"] != b["sha256"] and a["decoded"]["registers"] == b["decoded"]["registers"]
          and (a["firmware"], a["native"]) == (b["firmware"], b["native"]), "Unmatched baseline")
    result = {}
    for supply, record in zip(("J4_on", "J4_off"), records):
        cases = {}
        for case in record["decoded"]["cases"]:
            if case["name"] not in ("fixed_u1_v2", "fixed_v1_w2", "same_v_on_both_adcs"):
                continue
            raw = [(r["a"], r["b"]) for r in case["raw"]]
            check(len(raw) == 128, "Short capture")
            cases[case["name"]] = dict(n=len(raw), correlation=statistics.correlation(*zip(*raw)),
                sd_half_sum=statistics.stdev((x+y)/2 for x, y in raw),
                sd_half_difference=statistics.stdev((x-y)/2 for x, y in raw))
        check(len(cases) == 3, "Missing baseline")
        result[supply] = dict(sha256=record["sha256"], cases=cases)
    return result


def earlier_sd():
    """October observations span restarts and wiring changes; no matched intervention."""
    root = DATA / "live_bench_20261031"
    result = {}
    for stage, name in (("cable_removed", "direct_registers"), ("nucleo_only", "register_samples"),
                        ("adapter_only", "register_samples"), ("reconnected_15V", "direct_registers"),
                        ("cable_only_control", "register_samples"), ("15V_transition", "after_operator_15V_registers")):
        path = root / f"sd_{stage}_r1"
        manifest = json.loads((path/"saved_files_sha256.json").read_bytes())
        filename = name + ".json"
        raw = (path/filename).read_bytes()
        check(hashlib.sha256(raw).hexdigest() == manifest[filename], "Register snapshot changed")
        series = json.loads(raw)
        levels = []
        for sample in series if isinstance(series, list) else [series]:
            regs = {int(k,16): int(v,16) for k,v in sample["raw"].items()}
            high = bool(regs[0x48000010] & 64)
            check(high == sample["decoded"]["PA6_HIGH"] and regs[0x48000000] >> 12 & 3 == 2
                  and regs[0x4800000c] >> 12 & 3 == 1 and regs[0x48000020] >> 24 & 15 == 6
                  and regs[0x40012c44] & 0x9000 == 0x1000, "Unexpected PA6 or TIM1 state")
            levels.append("HIGH" if high else "LOW")
        result[stage] = dict(pa6=levels, sha256=manifest[filename])
        if stage == "15V_transition":
            log = (path/"status_compact.jsonl").read_bytes()
            check(hashlib.sha256(log).hexdigest() == manifest["status_compact.jsonl"], "SD log changed")
            rows = [json.loads(line) for line in log.splitlines()]
            check(all(r["PWM"] == 0 for r in rows), "Unexpected PWM")
            changes = [i for i in range(1,len(rows)) if rows[i-1]["SD"]["level"] != rows[i]["SD"]["level"]]
            check(len(changes) == 1 and changes[0]+1 < len(rows), "Reassess SD transition")
            i = changes[0]
            result[stage].update(status_sha256=manifest["status_compact.jsonl"],
                                 across_transition=[dict(pa6=r["SD"]["level"], ms=r["native_uptime_ms"],
                                                         age_ms=r["mc_age_ms"], pwm=r["PWM"])
                                                    for r in rows[i-1:i+2]])
    return result


def powered(bundle):
    run = inspect_run(bundle)
    if run["software_trip"]:
        epoch = json.loads((bundle.parent/"archive_receipt.json").read_bytes())["start_ms"]
        with zipfile.ZipFile(bundle) as z:
            p = {n:z.read(n) for n in z.namelist() if n.startswith("page_")}
        check(hashlib.sha256(bundle.read_bytes()).hexdigest() == run["archive_sha256"], "Capture changed")
        trip, rows = decode_trip_history(p, {i:p[f"page_{i:03}.bin"][7:39] for i in range(293,309)}, epoch)
        top = trip["timer_at_fault_handler"]["arr"]
        check(top == PWM_TOP and analyze_history(rows, top)["state"] == "comparable", "Discontinuous history")
        diff = [(r["adc1"]-r["adc2"])//16 for r in rows]
        steps = [b-a for a,b in zip(diff,diff[1:])]
        # Check both nearby programmed duty sets. CCR readback can be preload.
        # This is not a measurement of a gate edge or the analog settling time.
        gaps = [r["ccr_sample"]-max(r[k] for k in ("ccr_u","ccr_v","ccr_w")) for r in rows[-2:]]
        run.update(raw_adc1_minus_adc2_step=steps[-1], prior_max_abs_step=max(map(abs,steps[:-1])),
                   programmed_ccr4_minus_max_phase_ticks=gaps)
    if run["break_irq"] is not None:
        report = read_archive(bundle.parent)
        check(report["archive_sha256"] == run["archive_sha256"], "Archive changed")
        run["timeline_review"] = report
    return run


def main():
    check(__debug__, "Validation requires assertions")
    runs = [powered(p) for p in DATA.glob("*/vf*2026121[23]_*/capture/capture_pages.zip")]
    check(len(runs) == 11 and sum(r["software_trip"] for r in runs) == 7
          and sum(r["break_irq"] is True for r in runs) == 2, "Incomplete powered set")
    print(json.dumps(dict(physical_cause_confirmed=False, october=older(), october_sd=earlier_sd(), sparse_idle=idle(),
                          powered=sorted(runs, key=lambda x:x["run"])), indent=2))


if __name__ == "__main__":
    main()
