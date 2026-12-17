"""Offline comparison with novaksta VF_OL a42d1cf and LSO_FOC 30b9f51.
Only the local service ELF runs under Unicorn. No USB, network or motor commands.
"""
import argparse
import hashlib
import json
import math
import struct
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "artifacts/air56_start_guard_service"
ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"
PAIR = (2026121511, 2026121512)
BUS = 320
HALF = 5312
SQRT3 = math.sqrt(3)


def foc():
    import verify_air56_start_pulses as pulses

    # Version-specific pulse fixture accounts for zero/long/long/zero at START.
    with ExitStack() as stack:
        for obj, attr, value in [(pulses, "NEW", PAIR), (pulses, "ELF", ELF),
                                 (pulses, "OUT", OUT), (pulses.adc, "APERTURE", 184),
                                 (pulses.adc.startup, "NEW", PAIR)]:
            stack.enter_context(patch.object(obj, attr, value))
        result = {}
        for case, width, duration in (("zero", 0., 500), ("ideal", 0., 5000),
                                      ("loss", 2.4, 5000), ("locked", 2.4, 5000)):
            r = pulses.simulate(case, duration_ms=duration, narrow_us=width,
                                rotor_locked=case == "locked")
            if case in ("zero", "locked"):
                assert r["first_fault"] and r["stop_ms"] < duration
                if case == "zero":
                    assert r["first_run_ms"] is None
            else:
                assert r["first_run_ms"] and r["stop_ms"] == duration
                assert r["first_fault"] == 0 and r["speed_band_pass"]
            result[case] = r
        return dict(bus_V=321, frequency_Hz=5, model_only=True, cases=result)


def vf_reference(hz, *, flux=.157699, rated_rms=110., bus=BUS):
    """External acim_vf_control.c, open-loop amplitude law at given electrical Hz."""
    requested = 20. if abs(hz) < 10. else math.tau * abs(hz) * flux
    return min(requested, rated_rms * 1.4142, bus / 2.)


def curve():
    import verify_air56_scalar_ramp50 as scalar
    from verify_air56_lso_timing_aspep import TIM1
    from verify_air56_vf_reference import archived_peak

    link = scalar.setup(3)
    drive = struct.pack("<I", 50000)
    assert link.send(3, 1, drive)[1][31] == 1
    fw, s = link.fw, link.s
    link.emulate_running()
    fw.put(link.mc + 25, 4, "B")
    points, first_cap = [], None
    peak_step = previous = 0.
    for ms in range(1, 22001):
        if ms % 50:
            link.poll()
        else:
            assert link.send(3, 1, drive)[0][9] == 0
        if ms % 2:
            continue
        fw.call("TSK_MediumFrequencyTaskM1")
        if ms == 22000:
            break
        mhz = fw.get(s["air56_vf_millihz"], "H")
        assert mhz == min(50000, ms // 2 * 5)
        assert fw.get(TIM1 + 0x44) & 0x8000
        inc = fw.get(s["air56_vf_increment"])
        assert abs(inc * 16000 / 2**32 - mhz / 1000) < .00015
        counts = fw.get(s["air56_vf_voltage"], "h")
        assert 0 <= counts <= 25886
        if counts == 25886 and first_cap is None:
            first_cap = mhz
        volts = counts * BUS / (32767 * SQRT3)
        peak_step = max(peak_step, abs(volts - previous))
        previous = volts
        assert abs(volts - min(archived_peak(mhz), 25886*BUS/(32767*SQRT3))) < .02
        if mhz in (5, 1000, 5000, 9995, 10000, 30000, 40000, first_cap, 50000) and ms <= 20000:
            hz = mhz / 1000
            points.append(dict(hz=hz, ms=ms, elf_peak_V=volts, github_peak_V=vf_reference(hz),
                               github_law_air56_slope_V=vf_reference(hz, flux=.5717009, rated_rms=127.017059)))
    assert fw.get(link.trace + 20) == 1 and not fw.get(TIM1 + 0x44) & 0x8000
    assert first_cap and peak_step < .04
    return dict(stop_ms=ms, first_cap_Hz=first_cap/1000, max_2ms_step_V=peak_step,
                points=points, peak_to_line_rms=math.sqrt(1.5))


def pwm_scan():
    """Compare line voltages at matched amplitude. Counterfactual fixed CCR4 is ours."""
    import verify_air56_lso_adc_window as adc
    from verify_air56_lso_timing_aspep import Firmware, TIM1

    fw = Firmware(ELF)
    pwm = fw.sym["PWM_Handle_M1"]
    fw.put(TIM1 + 0x2c, HALF)
    fw.put(fw.sym["air56_scalar_bias"], 1, "B")
    results = []
    for magnitude, spacing in [(25886, 1), (int(20*SQRT3*32767/BUS), 16)]:
        peak = magnitude * BUS / (32767 * SQRT3)
        fixed_conflicts = samples = moved = 0
        max_error = 0.
        min_margin = HALF
        for angle in range(0, 65536, spacing):
            ab = fw.call("MCM_Rev_Park_Generic", magnitude << 16, angle)
            assert fw.call("PWMC_SetPhaseVoltage", pwm, ab) == 0
            *ccr, trigger = fw.words(TIM1 + 0x34, 4)
            assert all(0 <= v <= HALF for v in ccr)
            sector = fw.get(pwm + 122, "B")
            assert adc.legal_window(ccr, trigger, sector)
            fixed_conflicts += not adc.legal_window(ccr, HALF-128, sector)
            moved += trigger != HALF-128
            samples += 1
            min_margin = min(min_margin, *(trigger-v-771 if v < trigger else v-trigger-184 for v in ccr))
            # Remove the common component by comparing all three line-to-line voltages.
            delta = [v*BUS/HALF - peak*math.sin(math.tau*(angle/65536 + shift))
                     for v, shift in zip(ccr, (0., -1/3, 1/3))]
            max_error = max(max_error, max(delta)-min(delta))
        assert min_margin > 0 and max_error < .25, (min_margin, max_error)
        results.append(dict(peak_V=peak, angles=samples, max_line_error_V=max_error,
                            moved_trigger=moved, fixed_5184_conflicts=fixed_conflicts,
                            min_extra_ticks=min_margin))
    return results


def vf():
    import verify_air56_lso_adc_window as adc
    import verify_air56_scalar_ramp50 as scalar
    from verify_air56_vf_reference import archived_peak

    with patch.multiple(scalar, ELF=ELF, OUT=OUT, PAIR=PAIR), patch.object(adc, "APERTURE", 184):
        short = scalar.ramp(5, 5000)
        long = curve()
        print("V/f ramp", long["first_cap_Hz"], long["max_2ms_step_V"], flush=True)
        sweep = pwm_scan()
        print("PWM", sweep, flush=True)
        model = scalar.nominal_motor(archived_peak)
        return dict(bus_V=BUS, short=short, long=long, sweep=sweep, nominal=model,
                    nominal_scope="Averaged, ideal, no load. CCR evaluated every 8 carriers, no ADC noise.")


def variants(before, after):
    """Project the last *change*, keeping the previous sample and PWM history.
    At a half-LSB use both neighboring magnitudes with the same symmetry.
    """
    dx, dy = (y-x for x, y in zip(before, after, strict=True))
    yield "recorded", after
    yield "hold", before
    yield "adc1_only", (after[0], before[1])
    yield "adc2_only", (before[0], after[1])
    for name, total, sign in (("common", dx+dy, 1), ("difference", dx-dy, -1)):
        for step in sorted({total // 2, -(-total // 2)}):
            yield name, (before[0]+step, before[1]+sign*step)


def independent_result(channels, zeros, codes):
    # Rotation-invariant norm from both measured currents and the reconstructed third.
    i, j = (zeros["UVW".index(ph)] - raw*16 for ph, raw in zip(channels, codes, strict=True))
    twice_energy = 2 * (i*i + j*j + (i+j)**2)
    tripped = max(abs(i), abs(j), abs(i+j)) > 2252 or twice_energy > 3*2252**2
    return tripped, math.sqrt(twice_energy/3) * 3.3 / (65536 * .04 * 2.1)


def replay(rows, zeros, final):
    import verify_air56_break_adc_timeline as timeline
    from verify_air56_lso_timing_aspep import TIM1

    # Only the ADC path is driven. Do not synthesize a simultaneous hardware trip.
    link = timeline.start_capture()
    fw, s = link.fw, link.s
    pwm = s["PWM_Handle_M1"]
    for pos, zero in zip((0x88, 0x8c, 0x90, 0xa4), (*zeros, zeros[1])):
        fw.put(pwm + pos, zero)
    for i, row in enumerate(rows):
        fw.put(pwm + 0x7a, row["sector"]-1, "B")
        for n, label in enumerate(("ccr_u", "ccr_v", "ccr_w", "ccr_sample")):
            fw.put(TIM1 + 0x34 + 4*n, row[label])
        fw.put(TIM1, 0x131 if row["down"] else 0x121)
        fw.put(TIM1+0x24, row["cnt"])
        fw.put(TIM1+0x2c, HALF)
        fw.put(timeline.TIM1_SR, 0x5e)
        pair = [16*x for x in final] if i == len(rows)-1 else (row["adc1"], row["adc2"])
        for adc, code in zip((timeline.ADC1, timeline.ADC2), pair, strict=True):
            assert 0 <= code <= 65520 and not code % 16
            fw.put(adc+0x4c, 0)
            fw.put(adc+0x80, code)
            fw.put(adc, 0x40)
        fw.put(s["air56_current_probe_frame"], 0, "B")
        fw.put(timeline.DWT, fw.get(timeline.DWT)+10624)
        fw.put(s["air56_adc_stamp"], fw.get(timeline.DWT)-296)
        fw.call("ADC1_2_IRQHandler")
        code = fw.get(link.trace+28)
        assert code in (0, 64) and bool(fw.get(timeline.TIM1_BDTR) & timeline.MOE) == (code == 0)
        if i < len(rows)-1:
            assert not code
    return code == 64


def isolated(bundle, run):
    from air56_capture_archive import decode_trip_history
    from air56_trip_timing import replay_offsets

    epoch = json.loads((bundle.parent/"archive_receipt.json").read_bytes())["start_ms"]
    with zipfile.ZipFile(bundle) as z:
        packets = {n:z.read(n) for n in z.namelist() if n.startswith("page_")}
    pages = {i:packets[f"page_{i:03}.bin"][7:39] for i in range(293,309)}
    trip, rows = decode_trip_history(packets, pages, epoch)
    assert len(rows) == 16 and len({r["sector"] for r in rows}) == 1
    assert all(r[k] % 16 == 0 for r in rows for k in ("adc1", "adc2"))
    zeros = replay_offsets(run["native"], trip, rows)
    a, b = [tuple(row[k]//16 for k in ("adc1","adc2")) for row in rows[-2:]]
    checks = {}
    for kind, last in variants(a,b):
        triggered = replay(rows, zeros, last)
        expected, norm = independent_result(trip["adc_phases"], zeros, last)
        assert expected == triggered
        checks.setdefault(kind, []).append(dict(codes=last, trip=triggered, vector_equivalent_A=norm))
    assert checks["recorded"][0]["trip"] and not checks["hold"][0]["trip"]
    return dict(sha256=run["archive_sha256"], channels=trip["adc_phases"],
                elapsed_ms=run["elapsed_ms"], sector=run["sector"], command_hz=run["command_hz"],
                recorded_bif=run["bif_at_trip"], previous=a, zeros=zeros, tests=checks)


def events():
    import audit_air56_origins as origins
    import verify_air56_break_adc_timeline as timeline
    import verify_air56_scalar_ramp50 as scalar

    software, hardware, idle, other = {}, {}, [], []
    with patch.multiple(timeline, ELF=ELF, PAIR=PAIR), patch.multiple(scalar, ELF=ELF, PAIR=PAIR):
        for path in sorted((ROOT/"artifacts").glob("*/vf*2026121[23]_*/capture/capture_pages.zip")):
            run = origins.powered(path)
            native = run["native"]
            if run["software_trip"]:
                assert native not in software
                software[native] = isolated(path, run)
            elif run["break_irq"]:
                t = run["timeline_review"]
                assert t["sd_high_at_adc"] and not t["bif_at_adc"] and not t["sd_high_in_irq"]
                assert not t["irq_projection"]["sd_edge_time_measured"]
                link = timeline.start_capture()
                link.fw.put(timeline.GPIOA+0x10, link.fw.get(timeline.GPIOA+0x10) & ~timeline.SD)
                delta = t["irq_projection"]["irq_minus_trigger_ticks"]
                timeline.inject_break_irq(link, delta, real_scheduler=True)
                fault = link.fw.call("MCI_GetOccurredFaults", link.mc)
                assert fault == 0x400 and not link.fw.get(timeline.TIM1_BDTR) & timeline.MOE
                hardware[native] = dict(source=t, synthetic_irq_fault=hex(fault),
                                        trigger_to_irq_us=delta/170, pulse_width_us=None)
            else:
                other.append(run["archive_sha256"])
    assert (len(software), len(hardware), len(other)) == (7,2,2)
    seen = set()
    for path in sorted((ROOT/"artifacts").glob("air56_idle_watch_15*/20261216_0[012]*/audit.json")):
        data = json.loads(path.read_bytes())
        if path.parents[1].name == "air56_idle_watch_1506":
            # Earlier recorder exposes the state in the bracketing status files.
            for name in ("before.json", "after.json"):
                status = json.loads(path.with_name(name).read_bytes())
                assert status["state"] == "SAFE" and status["pwm"] == 0
            image = data["installed_elf_sha256"]
        else:
            assert data["moe"] is False and data["pair"] == list(PAIR)
            image = data["elf_sha256"]
        for r in data["reads"]:
            pairs = tuple(tuple(x//16 for x in p) for p in r["raw_pairs"])
            key = image, r["peak_index"], pairs
            if key in seen:
                continue
            seen.add(key)
            assert all(x % 16 == 0 for p in r["raw_pairs"] for x in p)
            dx, dy = (y-x for x,y in zip(pairs[0], pairs[1]))
            idle.append(dict(source=path.relative_to(ROOT).as_posix(), peak_index=r["peak_index"],
                             pairs=pairs, step=[dx,dy], common=(dx+dy)/2, difference=(dx-dy)/2,
                             sd_high=r["sd_high"], bif=r["bif"]))
    assert len(idle) >= 4
    return dict(software=software, break_only=hardware, other=other, idle=idle,
                scope="Only the last pair varies, no hardware Break in ADC replay. IRQ injected separately.",
                physical_cause_confirmed=False)


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to keep firmware checks enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["foc", "vf", "events"])
    case = parser.parse_args().case
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
              for p in (ELF, ELF.with_suffix(".bin"), OUT/"AIR56B2_profile.json")}
    assert ELF.with_suffix(".bin").read_bytes() == (
        OUT/"hardware_install_r1/nucleo_1512_flash_readback.bin").read_bytes()
    report = dict(pair=PAIR, inputs=hashes, pc_only=True, hardware_commands=0,
                  case=case, result={"vf": vf, "events": events, "foc": foc}[case]())
    target = ROOT / "artifacts/air56_reference_pc_1512" / (case + ".json")
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(target)


if __name__ == "__main__":
    main()
