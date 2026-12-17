"""Use the existing checked USB installer for the prepared scalar ramp pair."""
import argparse

from serial.tools.list_ports import comports

from install_air56_lso_uno_capture import install, io
from prepare_air56_scalar_ramp50 import BASE, BASE_PAIR, OUT, PAIR


def board_ports():
    ports = {(p.vid, p.pid, p.serial_number): p.device for p in comports()}
    targets = ((0x2341, 0x0078, io.UNO_SERIAL), (0x0483, 0x374E, io.STLINK_SERIAL))
    if not all(target in ports for target in targets):
        raise RuntimeError("Expected Uno Q and Nucleo ST-LINK USB devices")
    return tuple(ports[target] for target in targets)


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
