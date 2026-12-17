"""Decode a frozen short scalar run from disk. No networking, device commands or ACK."""

import argparse
import json
import struct
import zipfile
from pathlib import Path

from air56_tim1_capture import PAGES, decode_pin_evidence, save
from read_air56_lso_capture import decode, page_data


def review(path, *, include_pins=False):
    with zipfile.ZipFile(path) as z:
        if len(z.namelist()) != len(set(z.namelist())):
            raise ValueError("Duplicate archive entry")
        manifest = z.read("capture_identity.bin")
        magic, start, _, end, lower, upper, key = struct.unpack("<7I", manifest)
        if magic != 0x314B4341 or not key or upper >> 27:
            raise ValueError("Invalid manifest")

        def page(i):
            return page_data(z.read(f"page_{i:03}.bin"), i, start & 65535)[1]

        header = page(0)
        first, epoch, finish, rows, *_ = struct.unpack("<8I", header)
        if rows > 512 or epoch != start or finish != end:
            raise ValueError("Trace metadata")
        raw = (
            header
            + b"".join(page(i) for i in range(1, (rows + 1) // 2 + 1))[: 16 * rows]
        )
        if raw != z.read("capture.bin"):
            raise ValueError("Current trace mismatch")
        trace, _ = decode(raw)
        mask = lower | (upper << 32)
        pages = {i: page(i) for i in range(257, 316) if mask >> (i - 257) & 1}
        if 262 not in pages or pages[262][:4] != b"TIM1":
            raise ValueError("No short V/f TIM1 snapshot in this run")
        if mask & 3 not in (0, 3):
            raise ValueError("Truncated trip record")
        trip = bool(mask & 3)
        selected = {
            i: b
            for i, b in pages.items()
            if i in PAGES or (293 <= i <= 308 and not trip)
        }
        obs = [
            struct.unpack("<II5hH3f", pages[i]) for i in range(274, 290) if i in pages
        ]
        if any(r[0] != start for r in obs):
            raise ValueError("Mixed observation epochs")
        result = trace, selected, trip, obs
        if include_pins:
            data = pages.get(261, b"")
            pins = decode_pin_evidence(data, start) if data.startswith(b"PIN1") else None
            return (*result, pins)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    trace, pages, trip, obs, pins = review(args.archive, include_pins=True)
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output, pages, trace["start_ms"], trip, obs)
    if pins is not None:
        (args.output/"pin_evidence.json").write_text(json.dumps(pins, indent=2), encoding="utf-8")
    print(json.dumps(trace))
