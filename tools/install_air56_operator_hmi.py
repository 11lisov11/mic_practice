"""Verify the exact 1503/1502 Linux web bundle. Default is read-only."""
import argparse
import base64
import json
from pathlib import Path
import struct
import subprocess
import time

import air56_hmi_transaction as ui
from air56_release_guard import verify_tick_interval
from install_air56_lso_timing_aspep import SWD, inspect_layout, parse_registers
from install_air56_scalar_ramp50 import board_ports, io
from prepare_air56_operator_hmi import OUT, PAIR, ROOT, SEALED, prepare
from unoq_wifi_hmi_deploy import ssh_base


def snapshot_swd():
    board_ports()
    ui.idle(io.live_status())
    ui.require("mode=HotPlug" in SWD and "sn="+io.STLINK_SERIAL in SWD, "Probe identity")
    elf = SEALED/"image/ACIM-AIR56B2-LSO_FOC.elf"
    symbols, layout = inspect_layout(elf)
    bus, tick = symbols["BusVoltageSensor_M1"], symbols["uwTick"]
    start = time.monotonic_ns()//1000000
    log = subprocess.check_output(SWD+["-r32", hex(bus), "12", "-r32", hex(tick), "4",
        "-r32", "0x40012c0c", "8", "-r32", "0x40012c44", "4", "-r32", "0x48000010", "4",
        "-r32", "0x40012c60", "4"], timeout=12, text=True, encoding="utf-8", errors="replace")
    end = time.monotonic_ns()//1000000
    ui.require(io.STLINK_SERIAL in log and "Hot Plug" in log, "SWD identity")
    reg = parse_registers(log)
    raw = struct.pack("<3I", *(reg[bus+i] for i in (0, 4, 8)))
    scale = struct.unpack_from("<H", raw, layout["ConversionFactor"])[0]
    voltage = struct.unpack_from("<H", raw, layout["AvBusVoltage_d"])[0]*scale/65536
    bdtr = reg[0x40012c44]
    ui.require(scale == 416 and 0 <= voltage <= 2 and bdtr & 0x1000 and not bdtr & 0xc000
               and (bdtr >> 16) & 15 == 9 and reg[0x40012c0c] & 128 and not reg[0x40012c10] & 128
               and reg[0x48000010] & 64 and reg[0x40012c60] == 0x201, "Bus or Break")
    return dict(tick=reg[tick], read_start_ms=start, read_end_ms=end, bus_V=voltage,
                MOE=False, BKE=True, BIE=True, BIF=False, SD_HIGH=True)


def verify_bundle():
    import tempfile
    with tempfile.TemporaryDirectory() as work:
        rebuilt = prepare(Path(work))
    proof = json.loads((OUT/"pc_verification.json").read_bytes())
    release = json.loads((SEALED/"verification.json").read_bytes())
    files = ui.snapshot(OUT/"web_hmi")
    ui.require(ui.hashes(files) == ui.APPROVED and rebuilt == proof["inputs_sha256"] ==
               {"web_hmi/"+key: value for key, value in ui.APPROVED.items()}, "Reproduction")
    ui.require(proof["pair"] == list(PAIR) and proof["ui_checks"] is True
               and proof["source_images"] == release["images_sha256"]
               and proof["packet_tests"] == release["packet_tests"]
               and proof["replay"] and all(release[k] == v for k,v in proof["replay"].items()),
               "Offline validation")
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply-hmi-only-j1-j4-off", action="store_true")
    apply = parser.parse_args().apply_hmi_only_j1_j4_off
    ui.require(__debug__, "Assertions required")
    files = verify_bundle()
    ssh = ssh_base("192.168.1.138", 2222, "arduino", ROOT/".unoq_ssh/id_ed25519",
                   ROOT/".unoq_ssh/known_hosts")
    payload = {key: base64.b64encode(value).decode("ascii") for key, value in files.items()}
    script = Path(ui.__file__).read_bytes() + b"\nimport base64\n"
    script += b"content = " + json.dumps(payload).encode("ascii") + b"\n"
    script += (f"print(json.dumps(update({{k:base64.b64decode(v) for k,v in content.items()}}, {apply})))\n"
               .encode("ascii"))
    first, last = snapshot_swd(), snapshot_swd()
    ticks = verify_tick_interval(first, last)
    ui.idle(io.live_status())
    result = json.loads(subprocess.check_output(ssh+["python3 -B -"], input=script, timeout=100))
    ui.require(result["installed"] is apply and result["calibration_unchanged"]
               and result["web_files"] == (ui.APPROVED if apply else ui.BEFORE), "Readback")
    final = ui.idle(io.live_status())
    ui.require((final.get("air56_operator_schema") == 1) is apply, "Live schema")
    print(json.dumps(dict(**result, pre_swd=[first,last], tick_delta=ticks, final_swd=snapshot_swd(),
                          schema=final.get("air56_operator_schema"), pwm=final["pwm"]), indent=2))


if __name__ == "__main__":
    main()
