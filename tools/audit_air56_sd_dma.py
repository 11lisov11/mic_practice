"""Verify the frozen SD event and test which histories its event page can distinguish."""
import argparse
import json
import zipfile
from pathlib import Path

from air56_break_adc_timeline import PAGES, TIM2_HZ, check_legacy_snapshot, decode_timeline, delta
from air56_capture_archive import decode_uw_probe, decode_v_probe
from prepare_air56_break_adc_timeline import BASE, OUT
from prepare_air56_scalar_ramp50 import ROOT, digest
from read_air56_lso_capture import AMP, decode, decode_start, page_data
from verify_air56_break_adc_timeline import (
    BIF, DMA1, DMA_CH3, ELF, EXTI_PR1, GPIOA, MOE, RG0, RGS, SD, TIM1_BDTR,
    TIM2_CNT, start_capture,
)


def replay_event(epoch, end_ms, expected, *, exti_pending_at_break):
    """Inject peripheral state into the installed ELF model. No peripheral timing is emulated."""
    link = start_capture()
    fw, s = link.fw, link.s
    fw.put(link.trace + 12, epoch)
    fw.put(TIM1_BDTR, fw.get(TIM1_BDTR) & ~MOE)
    fw.put(TIM2_CNT, expected["break_first_irq_tick"])
    fw.put(GPIOA + 0x10, fw.get(GPIOA + 0x10) & ~SD)
    fw.put(EXTI_PR1, SD if exti_pending_at_break else 0)
    assert fw.get(DMA_CH3 + 4) == 1
    fw.call("AIR56_TimelineObserveBreak", expected["break_irq_tim1_sr"])
    if not exti_pending_at_break:
        # A later fall produces the EXTI event in this model. The first LOW at
        # PA6 was seen by Break, with no EXTI pending bit and no DMA beat yet.
        fw.put(GPIOA + 0x10, fw.get(GPIOA + 0x10) | SD)
        fw.put(GPIOA + 0x10, fw.get(GPIOA + 0x10) & ~SD)
        fw.put(EXTI_PR1, SD)
    fw.put(TIM2_CNT, expected["sd_dma_raw_tick"])
    fw.put(s["air56_timeline_sd_dma"], fw.get(TIM2_CNT))
    fw.put(DMA_CH3 + 4, 0)
    fw.put(DMA1, 1 << 9)  # TCIF3, no TEIF3.
    fw.put(RGS, 0)
    fw.put(link.trace + 4, 0)
    fw.put(link.trace + 16, end_ms)
    fw.put(link.trace + 20, 4)
    fw.put(TIM2_CNT, expected["frozen_tick"])
    fw.call("AIR56_TimelineFinalize", end_ms + 2)
    assert not fw.get(s["air56_timeline_armed"], "B") and fw.get(RG0) == 0
    return bytes(fw.cpu.mem_read(s["air56_timeline_event_page"], 32))


def audit(run):
    capture = run / "capture"
    bundle = capture / "capture_pages.zip"
    receipt = json.loads((capture / "archive_receipt.json").read_text())
    assert receipt["native_confirmed"] and digest(bundle) == receipt["archive_sha256"]
    epoch = receipt["start_ms"]
    with zipfile.ZipFile(bundle) as archive:
        assert archive.testzip() is None

        def read(index):
            return page_data(archive.read(f"page_{index:03}.bin"), index, epoch & 65535)[1]

        indices = [int(name[5:8]) for name in archive.namelist() if name.startswith("page_")]
        assert len(indices) == receipt["pages"]
        for index in indices:
            read(index)
        pages = {index: read(index) for index in PAGES}
        trace, rows = decode(archive.read("capture.bin"))
        start = decode_start(read(259) + read(260), epoch, trace["end_ms"], trace["stop_reason"])
        v = decode_v_probe(read(309), epoch)
        previous_uw_sector = decode_uw_probe(read(310), epoch)
    timeline = decode_timeline(pages, epoch)
    check_legacy_snapshot(timeline, json.loads((capture / "break_adc_timeline.json").read_text()))
    assert trace["first_fault"] == 0 and not {257, 258}.intersection(indices)
    assert start["motor_guard_causes"] == ["sd_low", "break_flag"]
    last = timeline["last_adc"]
    assert last["sector"] == v["sector"] == 1 and last["rank1"]["jdr"] == v["rank1"]
    assert last["rank2"]["jdr"][1] == v["v_by_adc"][1] and last["sd_high_observed"]
    assert not last["bif_observed"] and not last["overcurrent"] and not last["exti_pending_observed"]
    assert timeline["break_irq_tim1_sr"] & BIF and timeline["break_irq_sd_high"] is False
    assert timeline["sd_first_falling_dma_tick"] is None and not timeline["sd_dma_error"]
    assert timeline["sd_order"] == "unresolved"
    assert timeline["break_order"] == "adc_complete_before_bif_assertion"

    installed = json.loads((OUT / "hardware_install_r1/report.json").read_text())
    approved = json.loads((OUT / "verification.json").read_text())
    assert digest(ELF) == approved["images_sha256"][ELF.name]
    assert digest(ELF.with_suffix(".bin")) == installed["nucleo_hex_readback_sha256"]
    assert approved["current_limit_A"] == 1.35
    for file in ("Inc/air56_st_lso_limits.h", "Src/main.c"):
        assert digest(BASE / file) == digest(OUT / file)
    both_histories = {}
    for scenario, exti_pending in (("pending_dma_at_break", True), ("later_exti_event", False)):
        frozen = replay_event(epoch, trace["end_ms"], timeline, exti_pending_at_break=exti_pending)
        assert frozen == pages[311]
        both_histories[scenario] = {"exti_pending_at_break_in_model": exti_pending,
                                   "same_published_bytes": True}

    irq = timeline["break_first_irq_tick"]
    dma = timeline["sd_dma_raw_tick"]
    late_by = delta(dma, irq)
    assert late_by == 14197
    previous_trgo = timeline["previous_adc"]["trgo_tick"]
    period = delta(last["trgo_tick"], previous_trgo)
    approx_sd_rc_us = 10000 * 330e-12 * 1e6  # UM2014 Fig. 7, nominal component values.
    assert period == 10624
    v_first, v_repeat = [(zero - code) * AMP for zero, code in zip(v["zero_v"], v["v_by_adc"])]
    last_a, last_b = rows[-1][1:3]
    assert last_b == v["zero_v"][0] - last["rank1"]["jdr"][0]
    assert -last_a-last_b == previous_uw_sector["zero"][1] - last["rank1"]["jdr"][1]

    old_files = json.loads((OUT / "preserved_inputs_sha256.json").read_text())
    for name, value in old_files.items():
        assert digest(ROOT / name) == value, name
    assert digest(bundle) == receipt["archive_sha256"]
    return {
        "archive_sha256": receipt["archive_sha256"], "verified_pages": len(indices),
        "hardware_commands": 0, "protected_previous_files": len(old_files),
        "trace": trace, "motor_guard_causes": start["motor_guard_causes"],
        "current_limit_A": approved["current_limit_A"], "last_phase_currents_nominal_A": [
            current * AMP for current in (last_a, last_b, -last_a-last_b)],
        "v_first_and_repeat_nominal_A": [v_first, v_repeat],
        "max_reported_phase_current_nominal_A": max(max(row[3:6]) for row in rows) * AMP,
        "sample_interval_us": period * 1e6 / TIM2_HZ,
        "adc_observation_end_to_break_irq_us": delta(irq, last["observation_end_tick"]) * 1e6 / TIM2_HZ,
        "break_irq_to_dma_bus_read_ticks": late_by,
        "break_irq_to_dma_bus_read_us": late_by * 1e6 / TIM2_HZ,
        "sd_digital_samples": {"at_last_adc": "HIGH", "in_break_handler": "LOW"},
        "dma_replay": both_histories,
        "exti_pending_at_break_in_real_capture": None,
        "vcc_l_and_cin_waveforms_in_real_capture": False,
        "physical_sd_source_established": False, "delay_attributed_to_dma_arbitration": False,
        "ipm_datasheet": {"part": "STGIB15CH60TS-L", "cin_threshold_typ_V": 0.51,
                          "cin_threshold_range_V": [0.46, 0.56],
                          "internal_sd_sources": ["CIN comparator", "VCC undervoltage"],
                          "sd_hold_typ_us": {"CIN": 24, "UVLO": 70}},
        "schematic": {"sd_pullup_ohm": 10000, "sd_capacitance_pF": 330, "sd_rc_typ_us": approx_sd_rc_us,
                      "cin_phase_shunt_feed": "R18/R21/R24, D3/D4/D5, R23, R53 and C19"},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.run), indent=2))
