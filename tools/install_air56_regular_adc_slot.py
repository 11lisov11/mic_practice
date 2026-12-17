"""Use the checked USB installer for the separated ADC schedule."""
import argparse

from install_air56_lso_uno_capture import install, io
from install_air56_scalar_ramp50 import board_ports
from prepare_air56_regular_adc_slot import BASE, OUT, PAIR
from prepare_air56_scalar_ramp50 import PAIR as BASE_PAIR


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirmed-j1-off-both-usb", action="store_true", required=True)
    parser.parse_args()
    io.board_ports = board_ports
    raise SystemExit(install(
        out=OUT, pair=PAIR, previous_native=BASE,
        previous_uno=BASE/"image/UNOQ-LSO_CAPTURE.elf-zsk.bin",
        previous_uno_build=BASE_PAIR[0], verification="verification.json",
        expected_caps=3,
    ))
