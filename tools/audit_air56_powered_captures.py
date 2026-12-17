"""Reconcile December V/f fault frames and their adjacent ADC samples offline."""
import hashlib
import json
import struct
import zipfile
from pathlib import Path

from air56_capture_archive import decode_v_probe
from air56_event_review import read_archive
from read_air56_lso_capture import AMP, decode, decode_start, decode_trip, page_data

ROOT = Path(__file__).resolve().parents[1]


def check(ok, label):
    if not ok:
        raise ValueError(label)


def inspect_run(bundle):
    folder = bundle.parents[1]
    log = folder / "samples.jsonl"
    if log.exists():
        rows = [json.loads(line) for line in log.read_text(encoding="utf-8-sig").splitlines()]
    else:
        log = folder / "samples.json"
        rows = json.loads(log.read_bytes())
    snapshots = [r.get("status", r.get("data", r)) for r in rows]
    snapshots = [r for r in snapshots if isinstance(r, dict) and r.get("mc_fw_build")]
    versions = {r["mc_fw_build"] for r in snapshots}
    commands = {r.get("freq_cmd") for r in snapshots if r.get("freq_cmd")}
    volts = [r["bp_vdc"] for r in snapshots if r.get("bp_vbus_valid") == 1]
    check(len(versions) == len(commands) == 1 and volts and min(volts) > 20, folder)
    receipt = json.loads((bundle.parent / "archive_receipt.json").read_bytes())
    epoch = receipt["start_ms"]
    sha = hashlib.sha256(bundle.read_bytes()).hexdigest()
    check(receipt["native_confirmed"] and sha == receipt["archive_sha256"], bundle)
    with zipfile.ZipFile(bundle) as z:
        check(len(set(z.namelist())) == len(z.namelist()) and z.testzip() is None, "ZIP")
        pages = {}
        for name in z.namelist():
            if name.startswith("page_"):
                i = int(name[5:8])
                check(name == f"page_{i:03}.bin", name)
                pages[i] = page_data(z.read(name), i, epoch & 65535)[1]
        raw = z.read("capture.bin")
    meta, trace_rows = decode(raw)
    check(len(pages) == receipt["pages"] and meta["start_ms"] == epoch, "Identity")
    trace = b"".join(pages[i] for i in range(1 + (meta["rows"]+1)//2))
    check(trace[:len(raw)] == raw, "Trace differs from validated pages")
    start = decode_start(pages[259]+pages[260], epoch, meta["end_ms"], meta["stop_reason"])
    result = dict(run=folder.name, archive_sha256=sha, telemetry_sha256=hashlib.sha256(log.read_bytes()).hexdigest(),
                  native=versions.pop(), command_hz=commands.pop(), observed_bus_V=[min(volts), max(volts)],
                  elapsed_ms=meta["elapsed_ms"], reason=meta["stop_reason"],
                  guard=start.get("motor_guard_causes", []), software_trip=257 in pages,
                  max_logged_phase_nominal_A=max((max(r[3:6]) for r in trace_rows), default=0)*AMP)
    timeline = read_archive(bundle.parent) if 311 in pages else None
    result["break_irq"] = timeline["break_irq"] if timeline else None
    result["sd_high_in_irq"] = timeline["sd_high_in_irq"] if timeline else None
    if 257 not in pages:
        check(258 not in pages, "Partial trip")
        return result
    trip = decode_trip(pages[257]+pages[258], epoch)
    history = [struct.unpack("<4I4H2h2BH", pages[n]) for n in range(293, 309) if n in pages]
    previous, last = history[-2:]
    check(last[0] == previous[0]+1 and last[10] == previous[10] == trip["sampling_sector"]
          and last[8:10] == trip["phase_counts"][:2]
          and (last[2] & 65535, last[2] >> 16) == trip["jdr1"], "Trip history")
    result.update(bif_at_trip=bool(trip["timer_at_fault_handler"]["sr"] & 128),
                  sector=last[10], adc_phases=trip["adc_phases"],
                  previous_adc12=[(previous[2] & 65535) >> 4, previous[2] >> 20],
                  trip_adc12=[c >> 4 for c in trip["jdr1"]],
                  threshold_crossings=trip["phase_threshold_crossings"],
                  vector_trip=trip["vector_threshold_crossed"])
    if 309 not in pages or "V" not in trip["adc_phases"]:
        return result
    probe = decode_v_probe(pages[309], epoch)
    if timeline and "V" in timeline["comparison"].get("phases", {}):
        repeat = timeline["comparison"]["phases"]["V"]["rank2_nominal_A"]
        source = 312
    elif probe["same_frame_overcurrent"]:
        check(probe["rank1"] == list(trip["jdr1"]) and probe["sector"] == last[10]
              and probe["cycles"] <= trip["cycles_since_start"]
              and probe["trigger"] == trip["timer_at_fault_handler"]["ccr"][3], "V probe")
        channel = 2 - probe["v_first_adc"]
        repeat = (probe["zero_v"][channel]-probe["v_by_adc"][channel])*AMP
        source = 309
    else:
        return result
    first_channel = trip["adc_phases"].index("V")
    check(probe["zero_v"][first_channel] == trip["offset_counts"][1], "V offset")
    for frame in (previous, last):
        code = (frame[2] >> (16*first_channel)) & 65535
        check(probe["zero_v"][first_channel]-code == frame[9], "V reconstruction")
    prior = previous[9]*AMP
    first = last[9]*AMP
    result["v_nominal_A"] = dict(previous=prior, first=first, repeat=repeat,
                                 first_adc=first_channel+1, repeat_page=source,
                                 abs_first_minus_previous=abs(first-prior),
                                 abs_repeat_minus_previous=abs(repeat-prior))
    return result


if __name__ == "__main__":
    check(__debug__, "Keep validation assertions enabled")
    files = sorted((ROOT / "artifacts").glob("*/vf*2026121[23]_*/capture/capture_pages.zip"))
    check(files, "No December 12–13 V/f archives")
    print(json.dumps([inspect_run(path) for path in files], indent=2))
