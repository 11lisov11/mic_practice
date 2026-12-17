"""Verify the December short V/f runs and replay the installed profile offline."""
import hashlib
import json
import math
import statistics
import struct
import zipfile

from audit_air56_powered_captures import ROOT, check, inspect_run, page_data
import verify_air56_scalar_ramp50 as vf


def observer(bundle):
    profile = bundle.parents[2] / "AIR56B2_profile.json"
    pairs = json.loads(profile.read_bytes())["motor"]["polesPairs"]
    check(pairs == 1, "Unexpected motor")
    epoch = json.loads((bundle.parent/"archive_receipt.json").read_bytes())["start_ms"]
    with zipfile.ZipFile(bundle) as z:
        def unpack(n, layout):
            payload = page_data(z.read(f"page_{n:03}.bin"), n, epoch & 65535)[1]
            row = struct.unpack(layout, payload)
            check(row[0] == epoch, "Shadow epoch")
            return row[1:]

        rows = [unpack(n, "<II5hH3f") for n in range(274, 290)]
        samples, last, longest, flux, direct, field, slip = unpack(291, "<8I")
    check(0 <= last <= longest <= samples and 0 < samples
          and max(flux, direct, field, slip) <= samples, "Gate counters")
    windows = []
    for burst in (0, 1):
        block = rows[8*burst:8*(burst+1)]
        check([r[0] for r in block] == [17600 + 32000*burst + 400*i for i in range(8)],
              "Unexpected carrier timestamps")
        rpm = [r[-1]*60/(math.tau*pairs) for r in block]
        check(all(map(math.isfinite, rpm)), "Invalid model speed")
        windows.append(dict(seconds=[block[0][0]/16000, block[-1][0]/16000],
                            median_estimate_rpm=round(statistics.median(rpm), 2),
                            range_rpm=[round(min(rpm), 2), round(max(rpm), 2)]))
    return dict(model_only=True, windows=windows, checks=samples, longest_pass_ms=2*longest,
                failed_checks=dict(flux=flux, id_current=direct, field=field, slip=slip))


def archived(bundle):
    report = inspect_run(bundle)
    if report["command_hz"] != 5:
        return None
    if report["reason"] == 2:
        log = bundle.parents[1] / "samples.jsonl"
        rows = [json.loads(line)["data"] for line in log.read_text(encoding="utf-8-sig").splitlines()]
        active = [r for r in rows if isinstance(r, dict) and r.get("pwm") == 1]
        check(active and all(r["algorithm_selected"] == 1 and not r["enc_enabled"]
              and r["speed_measured_rpm"] is None and r["rpm_est_valid"] == 0
              and r["speed_source"] == "unavailable" and abs(r["speed"] - r["freq"]*60) < .001
              for r in active), "Recheck speed source")
        report.update(active_frames=len(active), shaft_speed_verified=False, shadow=observer(bundle))
    return report


def replay(base):
    manifest = json.loads((base/"verification.json").read_bytes())
    elf = base/"image/ACIM-AIR56B2-LSO_FOC.elf"
    digest = hashlib.sha256(elf.read_bytes()).hexdigest()
    check(digest == manifest["images_sha256"][elf.name], "ELF mismatch")
    old = vf.PAIR, vf.ELF
    try:
        vf.PAIR, vf.ELF = tuple(manifest["pair"]), elf
        return dict(pair=vf.PAIR, sha256=digest, pc_replay=vf.ramp(5, 5000))
    finally:
        vf.PAIR, vf.ELF = old


if __name__ == "__main__":
    check(__debug__, "Emulation needs assertions")
    artifacts = ROOT/"artifacts"
    captures = sorted(artifacts.glob("*/vf*20261212_*/capture/capture_pages.zip"))
    runs = [r for path in captures if (r := archived(path))]
    builds = [replay(artifacts/name) for name in
              ("air56_regular_adc_slot", "air56_adc_epoch", "air56_live_faults_release")]
    check(sorted(r["native"] for r in runs) == [2026121202, 2026121204, 2026121208]
          and sorted(r["native"] for r in runs if "shadow" in r) == [b["pair"][1] for b in builds[:2]]
          and builds[-1]["pair"] == (2026121503, 2026121502), "Missing build or capture")
    check(all(b["pc_replay"] == builds[0]["pc_replay"] for b in builds), "Profile changed")
    print(json.dumps(dict(builds=builds, captures=runs), indent=2, allow_nan=False))
