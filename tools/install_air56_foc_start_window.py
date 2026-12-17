"""Install and read back both AIR56 FOC images with J1 physically off."""
import argparse

from install_air56_lso_uno_capture import install
from prepare_air56_foc_start_window import NEW, OLD, OUT, SUPERVISOR


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--confirmed-j1-off-both-usb', action='store_true', required=True)
    parser.parse_args()
    raise SystemExit(install(out=OUT, pair=NEW, previous_native=SUPERVISOR,
        previous_uno=SUPERVISOR/'image/UNOQ-LSO_CAPTURE.elf-zsk.bin', previous_uno_build=OLD[0],
        verification='verification.json', verify_uart_startup=True, expected_caps=3))
