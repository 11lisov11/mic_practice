"""Read a completed OFF timing profile over the installed ST-LINK."""
import argparse
import json
import struct
import subprocess
from pathlib import Path

from install_air56_lso_uno_capture import SWD, inspect_layout, io
from install_air56_scalar_ramp50 import board_ports
from prepare_air56_off_dwt_irq import OUT, PAIR

TRACE = struct.Struct("<3I" + "7I" * 8)


def decode_irq_trace(blob):
    magic, written, omitted, *body = TRACE.unpack(blob)
    if magic != 0x31514944 or written > 8:
        raise ValueError("Invalid OFF DWT attribution record")
    keys = ("case", "iteration", "path", "total", "systick", "scheduler", "safety")
    rows = [dict(zip(keys, body[7*i:7*i+7])) for i in range(written)]
    if any(row["case"] >= 64 or row["iteration"] >= 8 or row["path"] not in (1, 2, 3)
           or row["total"] <= 4000 or row["scheduler"] + row["safety"] > row["systick"]
           for row in rows):
        raise ValueError("Invalid timing attribution data")
    return {"omitted": omitted, "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--scheduled", action="store_true", help="Read the scheduled 1217/1218 build")
    args = parser.parse_args()
    stage, pair = OUT, PAIR
    if args.scheduled:
        from prepare_air56_off_dwt_schedule import OUT as scheduled_stage, PAIR as scheduled_pair
        stage, pair = scheduled_stage, scheduled_pair
    board_ports()
    io.URL = "http://127.0.0.1:18080"
    status = io.live_status()
    if ((status["fw_build"], status["mc_fw_build"]) != pair or status["state"] != "SAFE"
            or status["pwm"] != 0 or status["hmi_hv_armed"] != 0 or status["mc_age_ms"] >= 300
            or not 0 <= status["bp_vdc"] < 20):
        raise RuntimeError("The diagnostic pair must report fresh OFF telemetry below 20 V")
    symbols, _ = inspect_layout(stage / "image/ACIM-AIR56B2-LSO_FOC.elf")
    args.out.mkdir(exist_ok=False)

    def read(symbol, size):
        path = args.out / (symbol + ".bin")
        command = SWD + ["-u", hex(symbols[symbol]), str(size), str(path)]
        result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=30)
        (args.out / (symbol + ".log")).write_text(result.stdout + result.stderr, encoding="utf-8")
        result.check_returncode()
        return path.read_bytes()

    identity, complete, maximum, observer, failures, *cases = struct.unpack(
        "<133I", read("air56_off_dwt", 4 * 133))
    if identity != 0x414C5331 or complete != 64 or maximum != max(cases[:64]):
        raise ValueError("The 64-case OFF test has not completed")
    trace = decode_irq_trace(read("air56_off_irq_trace", TRACE.size))
    outliers = {i: value for i, value in enumerate(cases[:64]) if value > 4000}
    if (len(trace["rows"]) + trace["omitted"] != len(outliers)
            or any(outliers.get(row["case"]) != row["total"] for row in trace["rows"])):
        raise ValueError("Attribution does not match the measured OFF timing cases")
    output = dict(pair=pair, cases=complete, failures=failures, max_cycles=maximum,
                  max_observer_cycles=observer, cases_over_limit=outliers, attribution=trace)
    (args.out / "report.json").write_text(json.dumps(output, indent=2) + "\n")
    print(json.dumps(output))


if __name__ == "__main__":
    main()
