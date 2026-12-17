"""Run a 5-second PC-only motor model and persist the exact UART replies for tests."""

import json
import struct
import zipfile

import verify_air56_lso_adc_window as ad
from prepare_air56_tim1_diag import ELF, OUT, PAIR
from read_air56_lso_capture import page_data
from verify_air56_adc_zero import polarize
from verify_air56_lso_timing_aspep import TIM1


def prepare(f, p):
    zeros = polarize(f, p)
    for off, val in {
        0: 0x131,
        8: 0x16,
        12: 0x81,
        24: 0x6868,
        28: 0x7868,
        36: 4800,
        48: 1,
        68: 0x2393C72,
    }.items():
        f.put(TIM1 + off, val)
    return zeros


def collect(link):
    packets = {}

    def fetch(n):
        link.fw.put(link.s["air56_uart_poll_cycles"], link.now * 170000)
        replies = link.send(8, 0, struct.pack("<BBIBB", 7, 0, n, 1, 0xA6))
        assert len(replies) == 3, n
        packets[n] = replies[2]
        return page_data(replies[2], n, start & 65535)[1]

    start = link.fw.get(link.trace + 12)
    meta = struct.unpack("<8I", fetch(290))
    extra = meta[4] | (meta[5] << 32)
    h = struct.unpack("<8I", fetch(0))
    for n in range(1, (h[3] + 1) // 2 + 1):
        fetch(n)
    for i in range(64):
        if extra >> i & 1:
            fetch(i + 257)
    with zipfile.ZipFile(OUT / "simulation_uart.zip", "w") as z:
        for n, b in packets.items():
            z.writestr(str(n), b)
    print("SIMULATION", h, len(packets), flush=True)


def run():
    ad.startup.NEW = PAIR
    ad.APERTURE = 184
    result = ad.model_from_timer(
        ELF,
        OUT,
        bus=320,
        caps=3,
        use_adc_irq=True,
        algorithm=1,
        expect_run=False,
        settled_from_s=4,
        prepare_feedback=prepare,
        output=collect,
        rotor_locked=False,
        report_speed_deviation=True,
        rpm_range=(240, 350),
    )
    (OUT / "simulation.json").write_text(json.dumps(result, indent=2))
    print("model", result["stop_ms"], result["checkpoints"][-1], result["first_fault"])


if __name__ == "__main__":
    run()
