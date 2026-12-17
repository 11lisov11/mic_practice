"""Verify first-Break register snapshots and page 314 in the compiled MCU build."""
import json
import struct
import tempfile
import zipfile
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ

import verify_air56_break_adc_timeline as timeline
import verify_air56_off_dwt_schedule as off
from air56_break_adc_timeline import BREAK_ENTRY_PAGE, PAGES, check_legacy_snapshot, decode_timeline
from prepare_air56_break_dma_entry import BASE, OUT, PAIR
from prepare_air56_scalar_ramp50 import ROOT, digest
from read_air56_lso_capture import page_data
from verify_air56_capture_ack import cfg

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"
RUN = BASE / "vf_break_adc_50hz_20261213_174334_992678"
TCIF3, TEIF3 = 1 << 9, 1 << 11
CNDTR = timeline.DMA_CH3 + 4
ENTRY_SYMBOL = "air56_timeline_break_entry"


def original_capture():
    capture = RUN / "capture"
    receipt = json.loads((capture / "archive_receipt.json").read_text())
    bundle = capture / "capture_pages.zip"
    assert receipt["native_confirmed"] and digest(bundle) == receipt["archive_sha256"]
    epoch = receipt["start_ms"]
    with zipfile.ZipFile(bundle) as archive:
        pages = {n: page_data(archive.read(f"page_{n:03}.bin"), n, epoch & 65535)[1] for n in PAGES}
    old = decode_timeline(pages, epoch)
    check_legacy_snapshot(old, json.loads((capture / "break_adc_timeline.json").read_text()))
    return epoch, pages, old


def register_case(epoch, event, *, exti_before, remaining_before, isr,
                  exti_after=None, remaining_after=None, dma_later=True):
    link = timeline.start_capture()
    fw, s = link.fw, link.s
    fw.put(link.trace + 12, epoch)
    fw.put(s["air56_timeline_event_page"] + 4, epoch)
    start = event["break_first_irq_tick"]
    end = start + 48  # Peripheral time is injected, distinct from the CPU instruction count.
    fw.put(timeline.TIM2_CNT, start)
    fw.put(timeline.TIM1_BDTR, fw.get(timeline.TIM1_BDTR) & ~timeline.MOE)
    fw.put(timeline.GPIOA + 0x10, fw.get(timeline.GPIOA + 0x10) & ~timeline.SD)
    fw.put(timeline.EXTI_PR1, timeline.SD if exti_before else 0)
    fw.put(CNDTR, remaining_before)
    fw.put(timeline.DMA1, isr)
    end_reads = {timeline.TIM2_CNT: end}
    if exti_after is not None:
        end_reads[timeline.EXTI_PR1] = timeline.SD if exti_after else 0
    if remaining_after is not None:
        end_reads[CNDTR] = remaining_after

    hooks = []
    seen = set()

    def permit_change(cpu, access, addr, size, value, user_data):
        if addr in seen:
            fw.put(addr, end_reads[addr])
        seen.add(addr)

    for address in end_reads:
        hooks.append(fw.cpu.hook_add(UC_HOOK_MEM_READ, permit_change, begin=address, end=address))
    fw.calculate_dwt = True
    fw.call("AIR56_TimelineObserveBreak", event["break_irq_tim1_sr"])
    instructions = fw.instructions
    fw.calculate_dwt = False
    for hook in hooks:
        fw.cpu.hook_del(hook)

    entry = bytes(fw.cpu.mem_read(s[ENTRY_SYMBOL], 32))
    fw.put(timeline.TIM2_CNT, start + 70)
    fw.put(timeline.EXTI_PR1, timeline.SD)
    fw.put(CNDTR, 0)
    fw.call("AIR56_TimelineObserveBreak", event["break_irq_tim1_sr"])
    assert bytes(fw.cpu.mem_read(s[ENTRY_SYMBOL], 32)) == entry

    dma = event["sd_dma_raw_tick"] if dma_later else start - 100
    fw.put(s["air56_timeline_sd_dma"], dma)
    fw.put(timeline.DMA1, TCIF3 | (isr & TEIF3))
    fw.put(link.trace + 4, 0)
    fw.put(link.trace + 16, fw.get(s["uwTick"]) - 2)
    fw.put(link.trace + 20, 4)
    fw.put(timeline.TIM2_CNT, event["frozen_tick"])
    fw.call("AIR56_TimelineFinalize", fw.get(s["uwTick"]))
    pages = {311: bytes(fw.cpu.mem_read(s["air56_timeline_event_page"], 32)), BREAK_ENTRY_PAGE: entry}
    result = decode_timeline(pages, epoch, require_break_entry=True)["break_entry"]
    assert result["exti6_pending_before"] == exti_before
    assert result["exti6_pending_after"] == (exti_before if exti_after is None else exti_after)
    assert result["dma_cndtr_before"] == remaining_before
    assert result["dma_cndtr_after"] == (remaining_before if remaining_after is None else remaining_after)
    assert result["dma1_isr"] == isr and result["duration_ticks"] == 48
    return {**result, "observer_instructions": instructions}


def archive_regression():
    trip, duplicate = timeline.original_capture()
    link, pages, _ = timeline.replay(trip, duplicate, "overlap")
    pages[BREAK_ENTRY_PAGE] = bytes(link.fw.cpu.mem_read(link.s[ENTRY_SYMBOL], 32))
    epoch = link.fw.get(link.trace + 12)
    expected = decode_timeline(pages, epoch, require_break_entry=True)
    assert expected["break_entry"]["observation"] == "dma_complete_at_break"
    with tempfile.TemporaryDirectory() as folder:
        restored = timeline.archive(link, pages, Path(folder), missing_page=BREAK_ENTRY_PAGE)
        assert restored == {**expected, "primary_matches_trip_history": True}

    no_break, _, _ = timeline.replay(trip, duplicate, "adc_only")
    manifest = page_data(cfg(no_break, 7, 290)[2], 290)[1]
    upper = struct.unpack_from("<I", manifest, 20)[0]
    assert upper & (1 << 22) and not upper & (1 << 25)


def main():
    timeline.ELF, timeline.PAIR = ELF, PAIR
    epoch, old_pages, event = original_capture()
    cases = {
        "exti_pending_dma_remaining_at_break": dict(exti_before=True, remaining_before=1, isr=0),
        "exti_not_pending_at_break_dma_read_later": dict(exti_before=False, remaining_before=1, isr=0),
        "dma_complete_at_break": dict(exti_before=True, remaining_before=0, isr=TCIF3, dma_later=False),
        "changed_during_snapshot": dict(exti_before=False, exti_after=True, remaining_before=1,
                                        remaining_after=0, isr=TCIF3, dma_later=False),
        "dma_error_at_break": dict(exti_before=True, remaining_before=1, isr=TEIF3),
    }
    results = {}
    for state, inputs in cases.items():
        result = register_case(epoch, event, **inputs)
        assert result["observation"] == state, result
        results[state] = result
    try:
        decode_timeline(old_pages, epoch, require_break_entry=True)
    except ValueError:
        pass
    else:
        raise AssertionError("A new Break with missing page 314 must remain unacknowledged")
    archive_regression()

    off.BASE, off.OUT, off.PAIR, off.ELF = BASE, OUT, PAIR, ELF
    off.main()
    path = OUT / "preserved_inputs_sha256.json"
    preserved = json.loads(path.read_text())
    for path_to_keep in (RUN, BASE / "hardware_install_r1"):
        for file in path_to_keep.rglob("*"):
            if file.is_file():
                preserved[file.relative_to(ROOT).as_posix()] = digest(file)
    assert all(digest(ROOT / name) == expected for name, expected in preserved.items())
    path.write_text(json.dumps(preserved, indent=2) + "\n")
    report_path = OUT / "verification.json"
    report = json.loads(report_path.read_text())
    report.update(break_entry=results, archive_defers_ack_for_page_314=True,
                  no_page_314_without_break=True, old_timeline_raw_data_preserved=True,
                  protections_unchanged=True, preserved_files=len(preserved))
    report_path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"states": list(results), "archive_preservation": len(preserved)}))


if __name__ == "__main__":
    main()
