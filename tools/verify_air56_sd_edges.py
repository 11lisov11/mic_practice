"""Replay stored samples in the compiled ELF. No physical commands."""

from pathlib import Path
import json
import struct
import tempfile

from air56_break_adc_timeline import decode_timeline
from prepare_air56_sd_edges import OUT, BASE, PAIR
from prepare_air56_scalar_ramp50 import ROOT, digest
import verify_air56_break_adc_timeline as tl
import verify_air56_break_dma_entry as entry
import verify_air56_adc_advance as advance
import verify_air56_off_dwt_schedule as off

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"


def decode(pages, epoch):
    return decode_timeline(
        pages, epoch, require_break_entry=True, require_sd_edges=True
    )


def rejected(pages, epoch):
    try:
        decode(pages, epoch)
    except ValueError:
        return
    raise AssertionError("Invalid capture accepted")


def edge_replay():
    tl.ELF, tl.PAIR = ELF, PAIR
    tl.start_capture(occupied=True)
    trip, probe = tl.original_capture()
    reports = {}
    for mode, delay, expected in [
        ("overlap", 50605, "ordered_dma_reads"),
        ("overlap", 14197, "ordered_dma_reads"),
        ("overlap", None, "fall_only"),
        ("adc_only", None, "no_edges"),
        ("overcapture", None, "dma_error_or_overrun"),
    ]:
        link, pages, timeline = tl.replay(trip, probe, mode, return_after_ticks=delay)
        fw = link.fw
        assert not fw.get(tl.RG0 + 4) and not fw.get(tl.DMA_CH3 + 20) & 1
        epoch = timeline["start_ms"]
        if mode != "adc_only":
            pages[314] = bytes(fw.cpu.mem_read(link.s[entry.ENTRY_SYMBOL], 32))
        rejected(pages, epoch)
        pages[315] = bytes(fw.cpu.mem_read(link.s["air56_timeline_edges"], 32))
        event = decode(pages, epoch)
        edges = event["sd_edges"]
        assert edges["state"] == expected, edges
        if delay is None:
            assert edges["dma_read_separation_us"] is None
        else:
            assert abs(edges["dma_read_separation_us"] - delay / 170) < 1e-8
            assert event["break_entry"]["observation"] == "dma_complete_at_break"
            words = list(struct.unpack("<8I", pages[315]))

            def replace(k, value):
                copy = words.copy()
                copy[k] = value
                return {**pages, 315: struct.pack("<8I", *copy)}

            for idx in (0, 1, 2, 7):
                rejected(replace(idx, words[idx] ^ 1), epoch)
            for idx, val in (
                (3, words[2]),
                (3, words[2] - 1),
                (3, event["frozen_tick"] + 1),
                (5, 2),
                (6, 65536),
                (4, words[4] | 0x8000),
            ):
                assert (
                    decode(replace(idx, val), epoch)["sd_edges"][
                        "dma_read_separation_us"
                    ]
                    is None
                )
        if mode != "adc_only":
            rejected({k: v for k, v in pages.items() if k != 314}, epoch)
        with tempfile.TemporaryDirectory() as tmp:
            result = tl.archive(link, pages, Path(tmp), missing_page=315)
            assert result["sd_edges"] == edges
        reports[f"{mode}_{delay}"] = edges
    epoch, _, past = entry.original_capture()
    result = entry.register_case(
        epoch, past, exti_before=True, remaining_before=1, isr=0
    )
    assert result["observation"] == "exti_pending_dma_remaining_at_break"
    return reports


def main():
    reports = edge_replay()
    print("Paired DMA and interrupted page transfer passed", flush=True)
    advance.ELF = ELF
    adc = advance.captured_frame()
    off.BASE, off.OUT, off.PAIR, off.ELF = BASE, OUT, PAIR, ELF
    off.main()
    manifest = OUT / "preserved_inputs_sha256.json"
    old = json.loads(manifest.read_text())
    for folder in (
        BASE,
        BASE.parent / "air56_sd_groups_1224",
        BASE.parent / "air56_dma_polarity_1224",
    ):
        for directory in folder.iterdir():
            if directory.is_dir() and directory.name.startswith(
                ("pins_", "vf_adc_", "hardware_install_", "saleae_")
            ):
                for f in directory.rglob("*"):
                    if f.is_file() and "__pycache__" not in f.parts:
                        old.setdefault(f.relative_to(ROOT).as_posix(), digest(f))
    for name, value in old.items():
        assert digest(ROOT / name) == value, name
    manifest.write_text(json.dumps(old, indent=2) + "\n")
    path = OUT / "verification.json"
    report = json.loads(path.read_text())
    report.update(
        sd_dma_pc_cases=reports,
        paired_edges_on_target_verified=False,
        archive_defers_ack_for_page_315=True,
        first_break_preserved=True,
        preserved_files=len(old),
        captured_frame=adc,
        protections_unchanged=True,
    )
    path.write_text(json.dumps(report, indent=2) + "\n")
    print("Completed offline checks", PAIR, len(old))


if __name__ == "__main__":
    main()
