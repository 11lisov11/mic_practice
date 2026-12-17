"""Use the existing USB installer only for the verified paired SD release."""

import argparse
import json

from install_air56_lso_uno_capture import install, io
from install_air56_scalar_ramp50 import board_ports
from prepare_air56_sd_edges import BASE, BASE_PAIR, OUT, PAIR


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirmed-j1-off-both-usb", action="store_true", required=True
    )
    parser.parse_args()
    report = json.loads((OUT / "verification.json").read_text())
    if not (
        report["archive_defers_ack_for_page_315"]
        and report["first_break_preserved"]
        and report["protections_unchanged"]
        and report["current_limit_A"] == 1.35
    ):
        raise RuntimeError("Missing paired SD verification")
    board_ports()
    io.board_ports = board_ports
    raise SystemExit(
        install(
            out=OUT,
            pair=PAIR,
            previous_native=BASE,
            previous_uno=BASE / "image/UNOQ-LSO_CAPTURE.elf-zsk.bin",
            previous_uno_build=BASE_PAIR[0],
            verification="verification.json",
            expected_caps=3,
        )
    )
