"""Evaluate short V/f capture windows and the optional locked-rotor model offline."""

import argparse
import json
import struct
import zipfile

import numpy as np
from audit_air56_pwm_1604 import capture, root
from model_air56_tim1_diag import ELF, PAIR, ad, prepare
from prepare_air56_tim1_diag import OUT
from read_air56_lso_capture import AMP, decode, page_data


def locked():
    def freeze(link):
        def fetch(n):
            link.fw.put(link.s["air56_uart_poll_cycles"], link.now * 170000)
            p = link.send(8, 0, struct.pack("<BBIBB", 7, 0, n, 1, 0xA6))
            return page_data(p[2], n, start & 65535)[1]

        start = link.fw.get(link.trace + 12)
        h = fetch(0)
        raw = h + b"".join(fetch(i) for i in range(1, 251))
        decode(raw)
        (OUT / "sim_locked.bin").write_bytes(raw)

    ad.startup.NEW = PAIR
    ad.APERTURE = 184
    r = ad.model_from_timer(
        ELF,
        OUT,
        bus=320,
        caps=3,
        use_adc_irq=True,
        algorithm=1,
        expect_run=False,
        settled_from_s=4,
        prepare_feedback=prepare,
        output=freeze,
        rotor_locked=True,
        report_speed_deviation=True,
        rpm_range=(240, 350),
        sample_currents=None,
        expected_fault=None,
    )
    (OUT / "sim_locked.json").write_text(json.dumps(r, indent=2))
    print(r["first_fault"], r["current_vector_peak_A"])


def stats(raw, sim):
    h, r = decode(raw)
    a = np.array(r)
    t = a[:, 0] / 170000000
    sel = (t >= 3.1) & (t < 4.9)
    v = a[sel, 1:3]
    phases = np.column_stack([v, -v.sum(axis=1)]) * AMP
    theta = t[sel] * 2 * np.pi * 5
    c = np.linalg.lstsq(
        np.column_stack([np.ones(len(theta)), np.sin(theta), np.cos(theta)]),
        phases,
        rcond=None,
    )[0]
    return dict(
        n=len(phases),
        simulated=sim,
        rms5_mA=(np.hypot(*c[1:, :]) / np.sqrt(2) * 1000).round(2).tolist(),
        rms_all_mA=(np.sqrt(np.mean(phases**2, axis=0)) * 1000).round(2).tolist(),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--locked", action="store_true")
    if parser.parse_args().locked:
        locked()
    with zipfile.ZipFile(OUT / "simulation_uart.zip") as z:
        raw = b"".join(page_data(z.read(str(n)), n)[1] for n in range(251))
        out = {
            "simulated_free": stats(raw, True),
            "simulated_locked": stats((OUT / "sim_locked.bin").read_bytes(), True),
        }
    for k in (1208, 1604):
        with zipfile.ZipFile(root / capture(k)[0]["archive"]) as z:
            out[str(k)] = stats(z.read("capture.bin"), False)
    print(out)
    print(json.loads((OUT / "sim_locked.json").read_bytes())["checkpoints"][-1])
    (OUT / "comparison.json").write_text(json.dumps(out, indent=2))
