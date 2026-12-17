"""Offline comparison of V/f command paths and captured phase currents. No board access."""

import csv
import hashlib
import json
import math
import struct
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import verify_air56_scalar_ramp50 as scalar
from elftools.elf.elffile import ELFFile
from read_air56_lso_capture import AMP, decode, page_data
from verify_air56_lso_timing_aspep import TIM1, Firmware
from verify_air56_vf_scurve import expected_mhz

root = Path(__file__).resolve().parents[1] / "artifacts"
dirs = {
    2510: (root / "live_bench_20261024/current_adc_apex_fix_r1") / "build/nucleo",
    1204: root / "air56_regular_adc_slot/image",
    1208: root / "air56_adc_epoch/image",
    1604: root / "air56_cold_dwt_service/image",
}
elf = {k: next(p.glob("*.elf")) for k, p in dirs.items()}

OUT = root / "air56_pwm_1604_review"
OUT.mkdir(exist_ok=True)
EVENT = root / "air56_idle_watch_1604/event_review_1436_1797421019746"


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def verify_images():
    result = {}
    for k, path in elf.items():
        binary = path.with_suffix(".bin").read_bytes()
        with path.open("rb") as f:
            e = ELFFile(f)
            n = 0
            for seg in e.iter_segments():
                pos = seg["p_paddr"] - 0x08000000
                if (
                    seg["p_type"] == "PT_LOAD"
                    and seg["p_filesz"]
                    and 0 <= pos < 0x20000
                ):
                    assert binary[pos : pos + len(seg.data())] == seg.data(), (k, pos)
                    n += len(seg.data())
            assert n > 10000
        result[k] = dict(
            bytes_compared=n, bin_sha256=sha(binary), elf_sha256=sha(path.read_bytes())
        )
    assert (
        result[2510]["bin_sha256"]
        == json.loads(
            (root / "air56_vf_reference_2509_2510/comparison.json").read_bytes()
        )["historical_images_sha256"]["build/nucleo/ACIM-NUCLEOG431RB-IPM15B-VF_OL.bin"]
    )
    return result


def ramp(k):
    series = []
    with patch.multiple(
        scalar,
        OUT=dirs[k].parent,
        ELF=elf[k],
        PAIR=(2026120000 + k - 1, 2026120000 + k),
    ):
        res = scalar.ramp(
            5,
            5000,
            expected_mhz=expected_mhz if k == 1604 else None,
            observe=lambda *row: series.append(row),
        )
    print(k, res, flush=True)
    return series


def make(k):
    fw = Firmware(elf[k])
    fw.put(TIM1 + 0x2C, 5312)
    if k == 2510:
        a = fw.sym["ACIM_VF_Component_M1"]
        assert (
            fw.get(a + 4) == fw.sym["PWM_ParamsM1"]
            and fw.get(a + 20, "f") == 20.0
            and fw.get(a + 44, "f") == 16000.0
        )
        fw.put(a + 28, 5.0, "f")
        fw.put(a + 80, 160.0, "f")
    return fw


def pwm(fw, k, angle, v=0):
    if k == 2510:
        a = fw.sym["ACIM_VF_Component_M1"]
        fw.put(a + 36, angle * math.tau / 65536, "f")
        assert fw.call("ACIM_VF_Controller", a) == 0
    else:
        ab = fw.call("MCM_Rev_Park_Generic", v << 16, angle)
        assert fw.call("PWMC_SetPhaseVoltage", fw.sym["PWM_Handle_M1"], ab) == 0
    return fw.words(TIM1 + 0x34, 4)


def stats(ccr):
    phases = ccr[:, :3].astype(float)
    phaseV = (phases - phases.mean(axis=1, keepdims=True)) * 320 / 5312
    v = 2 * np.fft.rfft(phaseV, axis=0)[1] / len(phases)
    lines = phaseV - np.roll(phaseV, -1, axis=1)
    return dict(
        ccr_min=int(phases.min()),
        ccr_max=int(phases.max()),
        duty_range_pct=[
            round(float(op(phases)) * 100 / 5312, 4) for op in (np.min, np.max)
        ],
        phase_fundamental_peak_V=np.abs(v).round(5).tolist(),
        fundamental_angle_deg=np.angle(v, deg=True).round(3).tolist(),
        line_rms_V=np.sqrt(np.mean(lines**2, axis=0)).round(5).tolist(),
        center_range_counts=[
            round(float(op(phases.mean(axis=1))), 2) for op in (np.min, np.max)
        ],
        ccr4_observed_in_call=sorted(set(map(int, ccr[:, 3]))),
    )


def compare():
    assert __debug__
    report = dict(images=verify_images())
    series = {k: ramp(k) for k in (1204, 1208, 1604)}
    assert series[1204] == series[1208]
    assert len({seq[-1][1:] for seq in series.values()}) == 1
    v = series[1604][-1][-1]
    report["ramp"] = {
        k: dict(
            first_5000_mHz_ms=next(t for t, x, _, _ in seq if x == 5000),
            plateau_counts=seq[-1][-1],
            plateau_increment=seq[-1][-2],
        )
        for k, seq in series.items()
    }
    with (OUT / "ramp.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            ["ms", "1208_mHz", "1208_phase_peak_V", "1604_mHz", "1604_phase_peak_V"]
        )
        for a, b in zip(series[1208], series[1604]):
            w.writerow(
                [
                    a[0],
                    a[1],
                    a[3] * 320 / (32767 * math.sqrt(3)),
                    b[1],
                    b[3] * 320 / (32767 * math.sqrt(3)),
                ]
            )
    comp = {}
    for k in dirs:
        fw = make(k)
        comp[k] = np.array([pwm(fw, k, (i * 65536) // 3200, v) for i in range(3200)])
        print("Captured", k, stats(comp[k]), flush=True)
    report["plateau"] = {k: stats(x) for k, x in comp.items()}
    # 2510 writes only the three phase registers in ACIM_VF_Controller.
    report["plateau"][2510]["ccr4_observed_in_call"] = None
    report["equal_to_1604"] = {
        k: dict(
            equal_phases=int(np.all(x[:, :3] == comp[1604][:, :3], axis=1).sum()),
            equal_adc=int(np.sum(x[:, 3] == comp[1604][:, 3])),
        )
        for k, x in comp.items()
        if k != 2510
    }
    with (OUT / "compare_pwm.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            ["angle_deg"]
            + [str(k) + "_CCR" + str(i) for k in dirs for i in range(1, 5)]
        )
        for i in range(3200):
            w.writerow(
                [i * 360 / 3200, *comp[2510][i, :3], None]
                + [val for k in series for val in comp[k][i]]
            )
    (OUT / "replay.json").write_text(json.dumps(report, indent=2))
    print(report["equal_to_1604"])


def historical():
    records = []
    for path in (root / "live_bench_20261025").glob("*/powered_5hz_r1/report.json"):
        d = json.loads(path.read_bytes())
        if not d.get("physical_rotation_verified"):
            continue
        for item in d["samples"]:
            a = item["status"]
            if (
                a["pwm"]
                and a["freq"] == 5
                and a["mc_current_telemetry_valid"]
                and a["mc_fw_build"] == 2026102510
            ):
                records.append(
                    dict(
                        uno=a["fw_build"],
                        nucleo=a["mc_fw_build"],
                        bus=a["vdc"],
                        ms=a["run_elapsed_ms"],
                        phase_rms=a["mc_current_rms_a"],
                        operator_confirmed=True,
                        source=str(path.relative_to(root)),
                    )
                )
    assert {q["uno"] for q in records} == {2026102517, 2026102518}
    return records


def capture(k):
    if k == 1604:
        path = EVENT / "verified/capture_pages.zip"
        expected = json.loads((EVENT / "verified/analysis.json").read_bytes())[
            "archive_sha256"
        ]
    else:
        path = next(dirs[k].parent.glob("vf*5hz*/capture/capture_pages.zip"))
        expected = json.loads((path.parent / "archive_receipt.json").read_bytes())[
            "archive_sha256"
        ]
    assert sha(path.read_bytes()) == expected
    with zipfile.ZipFile(path) as z:
        header, rows = decode(z.read("capture.bin"))
        epoch = header["start_ms"]
        body = {
            int(n[5:8]): page_data(z.read(n), int(n[5:8]), epoch & 65535)[1]
            for n in z.namelist()
            if n.startswith("page_")
        }
        assert b"".join(body[i] for i in range(1 + (len(rows) + 1) // 2))[
            : 32 + 16 * len(rows)
        ] == z.read("capture.bin")
        obs = [struct.unpack("<II5hH3f", body[i]) for i in range(282, 290)]
        assert all(r[0] == epoch for r in obs)
        assert [r[1] for r in obs] == list(range(49600, 52800, 400))
        zvec = np.array(
            [complex(r[4], r[5]) * r[7] / (32767 * math.sqrt(3)) for r in obs]
        )
    a = np.array(rows)
    t = a[:, 0] / 170000000
    chosen = (t >= 3.1) & (t < 4.9)
    t = t[chosen]
    assert len(t) == 180
    uv = a[chosen, 1:3]
    counts = np.column_stack([uv, -uv.sum(axis=1)])
    phases = counts * AMP
    theta = t * math.tau * 5
    basis = np.column_stack([np.ones(len(t)), np.sin(theta), np.cos(theta)])
    coefficients = np.linalg.lstsq(basis, phases, rcond=None)[0]
    rms = np.hypot(*coefficients[1:, :]) / math.sqrt(2)
    return dict(
        archive=str(path.relative_to(root)),
        sha256=expected,
        header=header,
        sampled_rms_A=np.sqrt(np.mean(phases**2, axis=0)).tolist(),
        fundamental_A=rms.tolist(),
        last_burst_command_peak_V=np.abs(zvec).tolist(),
        last_burst_command_Hz=(
            np.abs(np.diff(np.unwrap(np.angle(zvec)))) / math.tau / 0.025
        ).tolist(),
        last_burst_command_angle_deg=np.angle(zvec, deg=True).tolist(),
        sample_times=t.tolist(),
        phase_u_A=phases[:, 0].tolist(),
    ), counts


def check_adc(k, counts):
    import verify_air56_adc_zero as zero

    f = Firmware(elf[k])
    f.cpu.mem_map(zero.REG, 4096)
    p = f.sym["PWM_Handle_M1"]
    zero.polarize(f, p)
    ccer = f.get(TIM1 + 0x20)
    assert ccer & 0x555 == 0x555
    tests = 0
    for tup in counts:
        # Match the 12-bit left-aligned readings, preserving the zero sum.
        u, v = (16 * round(int(x) / 16) for x in tup[:2])
        for sector in range(6):
            assert zero.adc_read(f, p, sector, (u, v, -u - v)) == [u, v]
            tests += 1
    return dict(cases=tests, ccer_after_offset_calibration=hex(ccer), mismatches=0)


def examine():
    result = dict(confirmed_runs=historical(), archives={}, adc={})
    meta = json.loads((OUT / "replay.json").read_bytes())
    for k in (1204, 1208, 1604):
        install = (
            dirs[k].parent
            / ("hardware_install_r2" if k == 1204 else "hardware_install_r1")
            / "report.json"
        )
        proof = json.loads(install.read_bytes())
        assert (
            proof["passed"]
            and proof["nucleo_hex_readback_sha256"]
            == meta["images"][str(k)]["bin_sha256"]
        )
        packet, counts = capture(k)
        result["archives"][k] = packet
        print(k, packet["fundamental_A"], packet["sampled_rms_A"], flush=True)
    ref = capture(1208)[1]
    for k in (1204, 1208, 1604):
        result["adc"][k] = check_adc(k, ref)
    (OUT / "archive_check.json").write_text(json.dumps(result, indent=2))
    print(result["adc"])


def model(k, locked):
    import verify_air56_adc_zero as zero
    import verify_air56_lso_adc_window as ad

    ad.startup.NEW = (2026120000 + k - 1, 2026120000 + k)
    ad.APERTURE = 184 if k == 1604 else 112
    obs = []

    def record(link, at):
        f = link.fw
        if at >= 3100 and at < 4900 and at % 10 == 0:
            pt = f.words(TIM1 + 0x34, 4)
            assert f.get(TIM1 + 0x20) & 0x555 == 0x555
            obs.append([at, *pt])

    res = ad.model_from_timer(
        elf[k],
        dirs[k].parent,
        bus=320,
        caps=3,
        use_adc_irq=True,
        algorithm=1,
        expect_run=False,
        settled_from_s=4,
        prepare_feedback=zero.polarize,
        observe_command=record,
        rotor_locked=locked,
        report_speed_deviation=True,
        rpm_range=(240, 350),
    )
    res.update(phase_output_samples=len(obs))
    print(
        k,
        locked,
        res["stop_ms"],
        res["checkpoints"][-1],
        res["first_fault"],
        flush=True,
    )
    (OUT / f"model_{k}_{'locked' if locked else 'free'}.json").write_text(
        json.dumps(res, indent=2)
    )


if __name__ == "__main__":
    if "--analysis-only" not in sys.argv:
        compare()
    examine()
    if "--model" in sys.argv:
        for k in (1604, 1208):
            model(k, False)
