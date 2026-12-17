"""Reconcile raw Break and ADC evidence without contacting the bench."""
import argparse
import hashlib
import json
import zipfile
from pathlib import Path

from air56_break_adc_timeline import decode_timeline
from air56_capture_archive import decode_uw_probe, decode_v_probe
from read_air56_lso_capture import AMP, decode, decode_trip, page_data


PWM_TOP = 5312  # AIR56 center-aligned TIM1, same tick rate as the TIM2 recorder


def adjacent_ranks(timeline):
    """Compare like channels one PWM period apart, without relying on stored zeros."""
    prev, last = timeline["previous_adc"], timeline["last_adc"]
    if not prev or not last or prev["sector"] != last["sector"]:
        return dict(state="missing_or_changed_sector")
    for frame in (prev, last):
        if frame["rank2"] is None or frame["trgo_tick"] is None or frame["trgo_overcapture"]:
            return dict(state="unverified_trigger")
        if any(x & 15 for rank in ("rank1", "rank2") for x in frame[rank]["jdr"]):
            return dict(state="unaligned")
    if (last["trgo_tick"] - prev["trgo_tick"] != 2 * PWM_TOP or
            prev["observation_end_tick"] >= last["trgo_tick"]):
        return dict(state="nonconsecutive")
    steps = []
    for rank in ("rank1", "rank2"):
        a, b = prev[rank], last[rank]
        if a["phases"] != b["phases"]:
            return dict(state="changed_channels")
        # Current convention is (zero - JDR), in 12-bit counts here.
        steps.append({phase: (x-y)//16 for phase, x, y in zip(b["phases"], a["jdr"], b["jdr"])})
    first, repeat = steps
    result = dict(state="comparable", rank1_step_lsb12=first, rank2_step_lsb12=repeat,
                  spacing_us=timeline["rank_spacing_us"], simultaneous=False,
                  repeat_minus_first_step_lsb12={p: repeat[p]-first[p] for p in first if p in repeat})
    if "V" in first and "V" in repeat:
        # The third shunt and repeated V are in different apertures from rank 1.
        # These are descriptive residuals, never a corrected current or a trip veto.
        combined = {**first, **repeat}
        base = combined["U"] + combined["W"]
        result["mixed_rank_sum_step_lsb12"] = [base+first["V"], base+repeat["V"]]
    return result


def irq_projection(timeline, probe, comparison, adjacent):
    """Project the IRQ observation only. The pin transition is not timestamped by this."""
    irq = timeline["break_first_irq_tick"]
    if irq is None:
        return dict(state="no_irq")
    adc = timeline["last_adc"]
    trigger = adc["trgo_tick"]
    if not probe or not comparison.get("probe_matches_frame") or not 0 < probe["trigger"] < PWM_TOP:
        return dict(state="unmatched_compare")
    if adjacent["state"] != "comparable":
        return dict(state="unverified_period")
    prev = timeline["previous_adc"]
    if "V" in prev["rank1"]["phases"]:
        prior = [None, None]
        for rank in (prev["rank1"], prev["rank2"]):
            i = rank["phases"].index("V")
            prior[i] = rank["jdr"][i]
        matched = probe["previous_eligible_v"] == prior
    else:
        matched = probe["previous_eligible_rank2"] == prev["rank2"]["jdr"]
    if not matched:
        return dict(state="unmatched_previous")
    if (trigger is None or adc["trgo_overcapture"] or not adc["moe_observed"] or
            not adc["observation_end_tick"] < irq <= timeline["frozen_tick"] or
            not 0 < irq-trigger < 2 * PWM_TOP):
        return dict(state="unverified_interval")
    # Dual-rank acquisition requires rising OC4REF on this firmware.
    phase = (probe["trigger"] + irq-trigger) % (2 * PWM_TOP)
    return dict(state="nominal", irq_minus_trigger_ticks=irq-trigger, ccr4=probe["trigger"],
                period_ticks=2*PWM_TOP, phase_ticks=phase, counter=min(phase, 2*PWM_TOP-phase),
                direction="up" if phase < PWM_TOP else "down", sd_edge_time_measured=False)


def compare_ranks(adc, probe, trip):
    """Always use the two ranks from 312. The probe may have advanced after a trip."""
    first, repeat = adc["rank1"], adc["rank2"]
    if repeat is None:
        return dict(state="single_rank")
    if probe is None:
        return dict(state="missing_offsets")
    is_v = "V" in first["phases"]
    phases = "V" if is_v else "UW"
    zeros = probe["zero_v" if is_v else "zero"]
    original = first["jdr"]
    second = repeat["jdr"]
    duplicate = ([original[0], second[1]] if first["phases"] == "VW" else
                 [second[0], original[1]] if is_v else second)
    same = (probe["sector"] == adc["sector"] and probe["rank1"] == original and
            probe["same_frame_overcurrent"] == adc["overcurrent"] and
            probe["v_by_adc" if is_v else "rank2"] == duplicate)
    if probe["same_frame_overcurrent"] and not same:
        raise ValueError("Probe claims the first trip but the two ADC ranks disagree")
    if trip:
        if same and (probe["cycles"] > trip["cycles_since_start"] or
                     probe["trigger"] != trip["timer_at_fault_handler"]["ccr"][3]):
            raise ValueError("Probe does not belong to the first-trip frame")
        for i, phase in enumerate(first["phases"]):
            if phase in phases and zeros[i] != trip["offset_counts"]["UVW".index(phase)]:
                raise ValueError("ADC offsets disagree with the first trip")
    comparisons = {}
    for phase in phases:
        a = first["phases"].index(phase)
        b = repeat["phases"].index(phase)
        x, y = zeros[a] - original[a], zeros[b] - second[b]
        comparisons[phase] = dict(adc_order=[a+1, b+1], rank1_nominal_A=x * AMP,
                                  rank2_nominal_A=y * AMP, difference_lsb12=(y-x)/16)
    return dict(state="paired", sample_page=312, offsets_page=309 if is_v else 310,
                probe_matches_frame=same, phases=comparisons)


def review(timeline, pages):
    epoch = timeline["start_ms"]
    trip = None
    if 257 in pages or 258 in pages:
        if not (257 in pages and 258 in pages):
            raise ValueError("Incomplete first-trip record")
        trip = decode_trip(pages[257] + pages[258], epoch)
    adc = timeline["last_adc"]
    result = dict(start_ms=epoch, break_irq=timeline["break_first_irq_tick"] is not None,
                  sd_high_in_irq=timeline["break_irq_sd_high"], sd_order=timeline["sd_order"],
                  sd_edges=timeline.get("sd_edges"), software_overcurrent=bool(trip),
                  physical_cause_confirmed=False)
    if adc is None:
        result["comparison"] = dict(state="missing_adc")
        return result
    if bool(trip) != adc["overcurrent"] or (trip and (
            adc["sector"] != trip["sampling_sector"] or tuple(adc["rank1"]["jdr"]) != trip["jdr1"])):
        raise ValueError("ADC timeline disagrees with the frozen first trip")
    is_v = "V" in adc["rank1"]["phases"]
    probe_page, decoder = (309, decode_v_probe) if is_v else (310, decode_uw_probe)
    probe = decoder(pages[probe_page], epoch) if probe_page in pages else None
    result.update(sector=adc["sector"], bif_at_adc=adc["bif_observed"],
                  sd_high_at_adc=adc["sd_high_observed"], trgo_valid=adc["trgo_tick"] is not None,
                  comparison=compare_ranks(adc, probe, trip))
    result["adjacent_ranks"] = adjacent_ranks(timeline)
    result["irq_projection"] = irq_projection(timeline, probe, result["comparison"], result["adjacent_ranks"])
    return result


def read_archive(folder):
    receipt = json.loads((folder / "archive_receipt.json").read_text())
    bundle = folder / "capture_pages.zip"
    sha = hashlib.sha256(bundle.read_bytes()).hexdigest()
    if not receipt["native_confirmed"] or receipt["archive_sha256"] != sha:
        raise ValueError("Unconfirmed archive or SHA-256 mismatch")
    epoch = receipt["start_ms"]
    with zipfile.ZipFile(bundle) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names) or archive.testzip() is not None:
            raise ValueError("Duplicate or corrupt archive member")
        pages = {}
        for name in names:
            if name.startswith("page_"):
                index = int(name[5:8])
                if name != f"page_{index:03}.bin":
                    raise ValueError("Unexpected capture page name")
                pages[index] = page_data(archive.read(name), index, epoch & 65535)[1]
        trace, _ = decode(archive.read("capture.bin"))
    if len(pages) != receipt["pages"] or trace["start_ms"] != epoch:
        raise ValueError("Capture receipt disagrees with trace")
    timeline = decode_timeline({n: pages[n] for n in range(311, 316) if n in pages}, epoch,
                               require_break_entry=315 in pages)
    if timeline is None:
        raise ValueError("Archive has no Break/ADC timeline")
    return dict(archive_sha256=sha, elapsed_ms=trace["elapsed_ms"], **review(timeline, pages))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    print(json.dumps({str(path): read_archive(path) for path in parser.parse_args().folders}, indent=2))
