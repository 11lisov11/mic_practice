"""Offline verification of the 2346 fixed-angle sample. No hardware transport."""
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np

run = Path(__file__).resolve().parent
cap = run / "capture"
root = run.parents[2]
stage = run.parent / "air56_start_quadrature"
sys.path[:0] = [str(root / "tools"), str(root)]
import verify_air56_bootstrap as boot
from read_air56_lso_capture import AMP, decode_axis_sample, decode_start_pairs, page_data


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


epoch, _ = page_data((cap / "page_000.bin").read_bytes(), 0)
meta = load(cap / "report.json")
start = meta["start_ms"]
assert epoch == (start & 65535)
assert hashlib.sha256((cap / "capture.bin").read_bytes()).hexdigest() == meta["sha256"]


def page(n):
    return page_data((cap / f"page_{n:03}.bin").read_bytes(), n, epoch)[1]


pair_summary = decode_start_pairs(page(271), start)
uv, vw = [decode_axis_sample(page(n), start) for n in (268, 269)]
assert uv["programmed_ccr"] == vw["programmed_ccr"]
assert all(r["ccer"] == 0x555 and r["bdtr"] == 0xbc72 for r in (uv, vw))
elf = next((stage / "image").glob("*.elf"))
assert hashlib.sha256(elf.read_bytes()).hexdigest() == load(stage / "usb_install_manifest.json")["images_sha256"][elf.name]
boot.NEW = (2026112345, 2026112346)
zeros = (*uv["used_offsets"], vw["used_offsets"][1], vw["used_offsets"][0])
link, pwm = boot.bench(elf, zeros)
fw = link.fw
fw.call("R3_2_SwitchOnPWM", pwm)
fw.put(link.mc + 25, 4, "B")  # START in the emulator only
# boot.bench skips peripheral initialization. Seed the R3_2_Init edge for
# the first conversion; subsequent conversions use the ELF's own scheduling.
fw.put(pwm + boot.member(elf, "ADCTriggerEdge"), 0x80, "H")
top = fw.get(boot.TIM1 + 0x2c)
dt_ticks = 2 * (uv["bdtr"] & 255)
assert top == 5312 and dt_ticks == 228


def aperture(ccr):
    # PWM1 on CH1-3, active-high complementary outputs. OC4REF rising
    # in PWM2 occurs on the upward count. No physical edge for CCR=0.
    *phase, sample = ccr
    previous = [sample - c for c in phase if c]
    following = [2 * top - c - sample for c in phase if c]
    assert all(c == 0 or c + dt_ticks < sample for c in phase)
    assert not previous or min(previous) > 771
    assert not following or min(following) > 112
    return dict(ccr=list(ccr), lower_command=["U", "V", "W"],
                ticks_after_last_compare=min(previous, default=None),
                ticks_to_next_compare=min(following, default=None))


def convert(d, q, shaped, raw_pair):
    fw.put(fw.sym["air56_stationary_vd"], 2918 if shaped else d, "h")
    fw.put(fw.sym["air56_stationary_word"], (d << 16) | (q & 65535))
    fw.put(fw.sym["air56_start_clamp_eighths"], 8 if shaped else 0, "B")
    seen = []

    def injected(channels):
        for address in (boot.ADC1, boot.ADC2):
            assert (fw.get(address + 0x4c) >> 7) & 3 == 1  # rising JEXTEN
        assert channels in ((1, 7), (7, 6))
        seen.append(channels)
        return raw_pair(channels)

    boot.conversion(link, pwm, injected)
    assert fw.get(boot.TIM1 + 0x44) & 0x8000
    return seen[0], fw.get(fw.sym["FOCVars"] + 10, "h") * AMP, fw.words(boot.TIM1 + 0x34, 4)


rows = {}
for case in ("captured", "known_current"):
    result = []
    for _ in range(8):
        def inputs(channels):
            record = uv if channels == (1, 7) else vw
            if case == "captured":
                return record["raw_jdr"]
            # Known stationary +d current, zero q; emulate 12-bit quantization.
            target = 0.505 * math.sqrt(3) / 2
            phases = (0, -target) if record is uv else (-target, target)
            return [16 * round((z - i / AMP) / 16) for z, i in zip(record["used_offsets"], phases)]

        channels, current, regs = convert(2918, 0, False, inputs)
        assert list(regs) == uv["programmed_ccr"]
        result.append((channels, current))
    assert len({ch for ch, _ in result}) == 2
    if case == "known_current":
        assert all(abs(value - 0.505) < 0.012 for _, value in result)
    rows[case] = {str(ch): value for ch, value in result}

peak = load(cap / "start_quadrature.json")
balance = load(cap / "start_balance.json")
modes = {}
for name, d, q in (("full_clamp", 2918, 0),
                   ("peak_command", peak["vd_at_peak_command_counts"], peak["vq_at_peak_command_counts"]),
                   ("final_command", balance["last_probe_vd_counts"], balance["last_probe_vq_counts"])):
    fw.put(fw.sym["air56_start_carrier"], 0, "B")
    frames = []
    for _ in range(4):
        _, _, regs = convert(d, q, True, lambda ch: (uv if ch == (1, 7) else vw)["used_offsets"])
        frames.append(aperture(regs))
    modes[name] = frames

def sample_bias(frames, latch_at_top):
    """Solve the ideal stationary motor's periodic ripple exactly per interval.

    Compare sample/hold time against the full pattern DC mean (which follows
    from the average stator voltage). Test both possible preload latch origins.
    The DC operating point here is a mathematical reference, not run 2346.
    """
    motor = load(stage / "AIR56B2_profile.json")["motor"]
    lm = 1.5 * motor["Lms"]
    inv_l = np.linalg.inv([[lm + motor["Lls"], lm], [lm, lm + motor["Llr"]]])
    system = -np.diag([motor["Rs"], motor["Rr"]]) @ inv_l
    rates, basis = np.linalg.eig(system)
    basis_inv = np.linalg.inv(basis)
    drive = np.array([1., 0.])
    period = 2 * top
    length = len(frames) * period
    events = {0, length}
    samples = set()
    latch_offset = top if latch_at_top else 0
    for idx, frame in enumerate(frames):
        *phase, trigger = frame["ccr"]
        base = idx * period
        events.add(base + latch_offset)
        for c in phase:
            for edge in (c, period - c):
                # After a top latch the next up-count edge is in the next carrier.
                time = (edge - latch_offset) % period + base + latch_offset
                events.add(time % length)
        # End of sample/hold: 3.5 trigger + 6.5 acquisition clocks, timer/ADC=4.
        samples.add(base + trigger + 40)
    events.update(samples)
    transitions = []
    volt_ticks = 0.
    times = sorted(events)
    for left, right in zip(times, times[1:]):
        mid = (left + right) / 2
        count = min(mid % period, period - mid % period)
        idx = int((mid - latch_offset) // period) % len(frames)
        _, cv, cw, _ = frames[idx]["ccr"]
        vd = 317. * (int(count < cw) - int(count < cv)) / math.sqrt(3)
        dt = (right - left) / 170e6
        phi = basis @ np.diag(np.exp(rates * dt)) @ basis_inv
        kick = np.linalg.solve(system, (phi - np.eye(2)) @ drive) * vd
        transitions.append((right, phi, kick))
        volt_ticks += vd * (right - left)
    period_phi = np.eye(2)
    forcing = np.zeros(2)
    for _, phi, kick in transitions:
        period_phi = phi @ period_phi
        forcing = phi @ forcing + kick
    flux = np.linalg.solve(np.eye(2) - period_phi, forcing)
    initial = flux.copy()
    mean = volt_ticks / length / motor["Rs"]
    errors = []
    for t, phi, kick in transitions:
        flux = phi @ flux + kick
        if t in samples:
            errors.append(float((inv_l @ flux)[0] - mean))
    assert np.allclose(initial, flux) and len(errors) == len(frames)
    return dict(min_A=min(errors), max_A=max(errors))


ripple = {name: {origin: sample_bias(frames, origin == "top") for origin in ("bottom", "top")}
          for name, frames in {"centered": [aperture(uv["programmed_ccr"])], **modes}.items()}
print(json.dumps(dict(capture_sha256=meta["sha256"], measured_plateau_timing=aperture(uv["programmed_ccr"]),
                      timer_MHz=170, dead_ticks=dt_ticks, pair_summary=pair_summary,
                      replay_Id_A=rows, reconstructed_command_frames=modes, ideal_periodic_sample_minus_mean=ripple,
                      limitations="CCR preload is not a gate trace. Aggregate windows are not a per-period scope capture."),
                 indent=2))
