"""Reproduce the measured idle outliers on the matching 1502 ELF, entirely offline."""
import argparse
import hashlib
import json
import re
import statistics
from pathlib import Path

from read_air56_lso_capture import AMP, decode_trip


def require(condition, label):
    if not condition:
        raise ValueError(label)


def phases(pair, zeros):
    """Sector 1 is V on ADC1, W on ADC2. Use left-aligned 16-bit units."""
    v, w = zeros[0] - pair[0], zeros[1] - pair[1]
    return -v - w, v, w


def crosses(currents):
    a, b, c = currents
    return max(abs(a), abs(b), abs(c)) > 2252 or 4*(a*a+a*b+b*b) > 3*2252**2


def read_series(folder, binary, addresses):
    raw = (folder / "result.json").read_bytes()
    report = json.loads(raw)
    require((folder / "readback.bin").read_bytes() == binary and
            hashlib.sha256(binary).hexdigest() == report["image_hash"], "Nucleo image")
    for row in (report["before"], report["after"]):
        require((row["fw_build"], row["mc_fw_build"]) == (2026121503, 2026121502)
                and row["state"] == "SAFE" and row["pwm"] == row["run_id"] == row["hmi_hv_armed"] == 0
                and 0 <= row["mc_age_ms"] < 300 and 0 <= row["bp_vdc"] < 20
                and row["mc_sd_live"]["level"] == "HIGH" and row["mc_sd_live"]["config_ok"],
                "Idle state not established")
    require(report["after"]["mc_good"] > report["before"]["mc_good"], "Stale telemetry")
    pairs = []
    for index, batch in enumerate(report["samples"]):
        log = (folder / f"samples_{index}.log").read_text(encoding="utf-8")
        if "swd_khz" in batch:
            rate = re.search(r"SWD freq\s*:\s*(\d+) KHz", log)
            require(rate and int(rate[1]) == batch["swd_khz"], "SWD speed mismatch")

        def values(address):
            return [int(x, 16) for x in re.findall(
                rf"(?im)^\s*0x{address:08x}\s*:\s*([0-9a-f]{{8}})\b", log)]

        regs = values(0x40012c44)
        irqs = re.findall(r"(?im)^\s*0x40012c0c\s*:\s*(\w{8})\s+(\w{8})", log)
        require(regs and len(regs) == len(irqs) == len(values(0x48000010)) and
                all(b & 0x1000 and not b & 0xc000 for b in regs) and
                all(int(ie, 16) & 128 and not int(sr, 16) & 128 for ie, sr in irqs) and
                all(pin & 64 for pin in values(0x48000010)), "Break/output snapshot")
        sectors = [(x >> 16) & 255 for x in values((addresses["PWM_Handle_M1"]+122) & ~3)]
        stamps = values(addresses["air56_adc_stamp"])
        require(sectors == batch["sector_zero_based"] == [0, 0] and stamps == batch["stamp"]
                and len(stamps) == 2 and 0 < (stamps[1]-stamps[0]) % 2**32 < 2**31,
                "Sector or sample stamp")
        data = [[x & 65535, x >> 16] for x in values(addresses["air56_trip_raw_pair"])]
        require(data and data == batch["pairs"] and all(not (a | b) & 15 for a, b in data),
                "Unaligned or mismatched ADC sample")
        pairs.extend(data)
    return pairs, hashlib.sha256(raw).hexdigest(), report["samples"]


def describe(pairs):
    require(len(pairs) > 1, "Missing samples")
    a, b = zip(*pairs)
    zeros = [statistics.median(x) for x in (a, b)]
    currents = [phases(p, zeros) for p in pairs]
    extreme = [i for i, x in enumerate(currents) if crosses(x)]
    return dict(pairs=len(pairs), median_left_aligned=zeros,
                correlation=statistics.correlation(a, b) if min(len(set(a)), len(set(b))) > 1 else None,
                max_abs_nominal_A=[max(map(abs, col))*AMP for col in zip(*currents)],
                peak_differential_lsb12=max(abs(v-w) for u, v, w in currents)/16,
                projected_trips=extreme)


def compare_read_rates(batches):
    """Compare equal blocks using a shared baseline. Probe speed also changes read cadence."""
    require(len(batches) >= 4 and len(batches) % 4 == 0, "Incomplete speed comparison")
    rates = [batch["swd_khz"] for batch in batches]
    require(rates == [8000, 1000, 1000, 8000] * (len(rates)//4), "Unexpected speed order")
    size = len(batches[0]["pairs"])
    require(size >= 2 and all(len(b["pairs"]) == size for b in batches), "Unequal batch sizes")
    medians = [statistics.median(c) for c in zip(*(p for b in batches for p in b["pairs"]))]
    results = {}
    for speed in sorted(set(rates)):
        selected = [b for b in batches if b["swd_khz"] == speed]
        pairs = [p for b in selected for p in b["pairs"]]
        components = [phases(p, medians) for p in pairs]
        sums = [a/16 for a, v, w in components]
        gaps = [((b["stamp"][1]-b["stamp"][0]) % 2**32) / 170 / size for b in selected]
        results[str(speed)] = dict(
            n=len(pairs), batches=len(selected), median_us_per_read=statistics.median(gaps),
            sd_lsb12=[statistics.stdev(c)/16 for c in zip(*pairs)],
            sum_sd_lsb12=statistics.stdev(sums),
            max_abs_sum_lsb12=max(map(abs, sums)),
            peak_reconstructed_u_nominal_A=max(map(abs, sums))*16*AMP,
            projected_trips=sum(crosses(row) for row in components))
    return dict(median_left_aligned=medians, by_khz=results, measured_without_debugger=False)


def audit(folder):
    import verify_air56_break_adc_timeline as fixture
    from verify_air56_lso_timing_aspep import Firmware
    from verify_air56_sd_edges import ELF, PAIR
    from prepare_air56_sd_edges import OUT

    manifest = json.loads((OUT / "verification.json").read_bytes())["images_sha256"]
    binary = ELF.with_suffix(".bin")
    for image in (ELF, binary):
        require(hashlib.sha256(image.read_bytes()).hexdigest() == manifest[image.name], image.name)
    pairs, digest, batches = read_series(folder, binary.read_bytes(), Firmware(ELF).sym)
    summary = describe(pairs)
    if any("swd_khz" in b for b in batches):
        require(all("swd_khz" in b for b in batches), "Missing SWD speed")
        summary["read_rate_comparison"] = compare_read_rates(batches)
    fixture.ELF, fixture.PAIR = ELF, PAIR
    trip, probe = fixture.original_capture()
    actual_zeros = trip["offset_counts"][1:]
    require(trip["sampling_sector"] == 1 and actual_zeros[0] == probe["zero_v"][0], "V/W calibration")
    matching = [i for i, p in enumerate(pairs) if crosses(phases(p, actual_zeros))]
    simulations = []
    for i in matching:
        pair = pairs[i]
        # Only the primary pair is from this idle snapshot. The ELF fixture
        # supplies running state, timing, offsets and a synthetic second rank.
        link, _, event = fixture.replay(dict(trip, jdr1=tuple(pair)), probe, "adc_only")
        saved = decode_trip(bytes(link.fw.cpu.mem_read(link.s["air56_trip_record"], 64)), event["start_ms"])
        require(saved["phase_counts"] == phases(pair, actual_zeros)
                and saved["jdr1"] == tuple(pair) and event["break_first_irq_tick"] is None
                and not link.fw.get(fixture.TIM1_BDTR) & fixture.MOE, "Unexpected emulated trip")
        simulations.append(dict(index=i, pair=pair, nominal_A=saved["phase_nominal_A"],
                                phases_over_limit=saved["phase_threshold_crossings"], moe_after=False))
    return dict(series=folder.name, series_sha256=digest, image_sha256=manifest[binary.name],
                idle=summary, replay_offsets=actual_zeros, emulated_trips=simulations,
                sampling_contiguous=False, bench_start=False, physical_cause_confirmed=False)


if __name__ == "__main__":
    require(__debug__, "Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    print(json.dumps([audit(f) for f in parser.parse_args().folders], indent=2))
