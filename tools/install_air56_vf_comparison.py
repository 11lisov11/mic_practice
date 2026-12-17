"""Install the bounded V/f and LSO pair while J1 is physically off."""
import argparse

from install_air56_lso_uno_capture import install
from prepare_air56_vf_receiver import BASE, OLD, NEW, OUT


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--confirmed-j1-off-both-usb', action='store_true', required=True)
    parser.parse_args()
    raise SystemExit(install(out=OUT, pair=NEW, previous_native=BASE,
        previous_uno=BASE / 'image/UNOQ-LSO_CAPTURE.elf-zsk.bin', previous_uno_build=OLD[0],
        verification='verification.json', verify_uart_startup=True, expected_caps=3,
        flash_native=False))
