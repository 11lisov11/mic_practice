"""Install the sealed Uno-only diagnostic update after USB and SWD safety checks."""

import argparse
from air56_release_guard import check_report
from install_air56_lso_uno_capture import install, io
from install_air56_scalar_ramp50 import board_ports
from prepare_air56_live_faults import OUT, BASE, PAIR, UNO
from verify_air56_live_faults import release_checks, tests
import json


def preflight():
    report = json.loads((OUT / "verification.json").read_text())
    check_report(report, PAIR, OUT)
    assert report["unchanged_native"] and all(
        report[k] == v for k, v in release_checks().items()
    )
    assert report["packet_tests"] == tests()
    print("Approved offline for Uno only", PAIR, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-uno-usb", action="store_true")
    args = parser.parse_args()
    preflight()
    if args.install_uno_usb:
        board_ports()
        io.board_ports = board_ports
        raise SystemExit(
            install(
                out=OUT,
                pair=PAIR,
                previous_native=BASE,
                previous_uno=BASE / "image" / UNO,
                previous_uno_build=2026121501,
                verification="verification.json",
                verify_uart_startup=True,
                expected_caps=3,
                flash_native=False,
            )
        )
