"""Compare the TIM1 snapshots after JDR reads. These are not ADC trigger times."""
import hashlib
import json
import statistics
import zipfile


def replay_offsets(native, trip, rows):
    """Verify both directly measured axes before replaying a fixed-sector history."""
    offsets = list(trip["offset_counts"])
    if len(rows) != 16 or any(row["sector"] != trip["sampling_sector"] for row in rows):
        raise ValueError("Expected 16 fixed-sector frames")
    for channel, phase in enumerate(trip["adc_phases"], 1):
        axis = "UVW".index(phase)
        observed = set()
        for row in rows:
            if row[f"adc{channel}_phase"] != phase:
                raise ValueError("ADC phase order changed")
            current = (row["ia"], row["ib"], -row["ia"]-row["ib"])[axis]
            observed.add(row[f"adc{channel}"] + current)
        if len(observed) != 1:
            raise ValueError("Unstable offset in ADC history")
        zero = observed.pop()
        if zero != offsets[axis]:
            # 1202 recorded PhaseBOffset (ADC2) even for a V sample taken on ADC1.
            if (native, phase, channel, offsets[axis], zero) != (2026121202,"V",1,33044,33047):
                raise ValueError("Unexplained offset mismatch")
            offsets[axis] = zero
    return tuple(offsets)


def analyze_history(rows, top):
    result = dict(state="unavailable", frames=len(rows), physical_cause_confirmed=False)
    if rows and all("regular_waiting" in row for row in rows):
        result["history_write"] = dict(
            regular_waiting=[row["regular_waiting"] for row in rows],
            systick_remaining_min_ticks=[row["systick_remaining_min_ticks"] for row in rows],
            systick_period_ticks=85000, resolution_ticks=8)
    if len(rows) != 16:
        return dict(result, reason="short_history")
    if top != 5312 or not all(r["down"] and not r["bootstrap"] and 0 <= r["cnt"] <= top
                              and r["ccr_sample"] == rows[-1]["ccr_sample"]
                              and r["sector"] == rows[-1]["sector"] for r in rows):
        return dict(result, reason="timer_or_sampling_plan_changed")
    if any((r["adc1"] | r["adc2"]) & 15 for r in rows):
        return dict(result, reason="unexpected_alignment")
    # Reject gaps without imposing a fixed interrupt latency.
    if any(b["sequence"] != a["sequence"] + 1 or
           abs(b["cycles"] - a["cycles"] - 2*top) >= top
           for a, b in zip(rows, rows[1:])):
        return dict(result, reason="discontinuous_history")
    cnt = [r["cnt"] for r in rows]
    center = statistics.median(cnt[:-1])
    # Down-counting, hence lower CNT means a later CPU observation.
    lag = [center-c for c in cnt]
    channels = {}
    for key in ("adc1", "adc2"):
        codes = [r[key] >> 4 for r in rows]
        steps = [b-a for a,b in zip(codes, codes[1:])]
        channels[key] = dict(phase=rows[-1][key+"_phase"], codes=codes,
                             final_delta=steps[-1], prior_max_abs_delta=max(map(abs, steps[:-1])))
    return dict(result, state="comparable", trigger_compare=rows[-1]["ccr_sample"],
                nominal_eight_periods_us=round(8*2*top/170, 6), cnt=cnt,
                cpu_read_lag_ticks=lag, prior_largest_lag_frames_before_trip=[
                    15-i for i, x in enumerate(lag[:-1]) if x == max(lag[:-1])],
                channels=channels)


def audit(bundle):
    from air56_break_adc_timeline import decode_timeline
    from air56_capture_archive import decode_trip_history
    from audit_air56_powered_captures import check, inspect_run
    from read_air56_lso_capture import page_data
    run = inspect_run(bundle)
    if not run["software_trip"] and not run["break_irq"]:
        return None
    epoch = json.loads((bundle.parent/"archive_receipt.json").read_bytes())["start_ms"]
    with zipfile.ZipFile(bundle) as z:
        packets = {n:z.read(n) for n in z.namelist() if n.startswith("page_")}
    check(hashlib.sha256(bundle.read_bytes()).hexdigest() == run["archive_sha256"], "Archive changed")
    def pages_in(first, last):
        return {i:page_data(packets[f"page_{i:03}.bin"], i, epoch & 65535)[1]
                for i in range(first, last+1) if f"page_{i:03}.bin" in packets}

    pages = pages_in(293, 308)
    if not run["software_trip"]:
        timeline = decode_timeline(pages_in(311, 315), epoch)
        adc = timeline["last_adc"]
        check(not pages and adc and adc["trgo_tick"] is not None, "Reassess Break-only capture")
        return dict(native=run["native"], archive_sha256=run["archive_sha256"], start_ms=epoch,
                    state="break_without_trip_history", physical_cause_confirmed=False,
                    bif_at_adc=adc["bif_observed"], sd_high_at_adc=adc["sd_high_observed"],
                    sd_high_in_irq=timeline["break_irq_sd_high"], sd_order=timeline["sd_order"],
                    relative_to_trgo=timeline["relative_to_trgo"])
    trip, rows = decode_trip_history(packets, pages, epoch)
    return dict(native=run["native"], archive_sha256=run["archive_sha256"],
                start_ms=epoch, **analyze_history(rows, trip["timer_at_fault_handler"]["arr"]))


if __name__ == "__main__":
    from audit_air56_powered_captures import ROOT, check
    check(__debug__, "Keep validation assertions enabled")
    bundles = sorted((ROOT/"artifacts").glob("*/vf*2026121[23]_*/capture/capture_pages.zip"))
    results = [r for p in bundles if (r := audit(p))]
    check(len(bundles) == 11 and len(results) == 9 and
          sum(r["state"] == "comparable" for r in results) == 7, "Missing December captures")
    print(json.dumps(sorted(results, key=lambda x:x["native"]), indent=2))
