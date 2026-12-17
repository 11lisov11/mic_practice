"""Install the sealed ADC/Break timeline images with the existing USB interlocks."""
import argparse

from install_air56_lso_uno_capture import install, io
from install_air56_scalar_ramp50 import board_ports
from prepare_air56_break_adc_timeline import BASE, BASE_PAIR, OUT, PAIR


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirmed-j1-off-both-usb", action="store_true", required=True)
    parser.parse_args()
    board_ports()
    io.board_ports = board_ports
    raise SystemExit(install(
        out=OUT, pair=PAIR, previous_native=BASE,
        previous_uno=BASE / "image/UNOQ-LSO_CAPTURE.elf-zsk.bin",
        previous_uno_build=BASE_PAIR[0], verification="verification.json",
        expected_caps=3,
    ))
