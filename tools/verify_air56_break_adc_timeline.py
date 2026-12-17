"""Replay the preserved V/W fault in the release ELF and verify archived timing."""
import json
import struct
import tempfile
import zipfile
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

import verify_air56_off_dwt_schedule as off
import verify_air56_scalar_ramp50 as scalar
from air56_break_adc_timeline import PAIR, SD_EDGES_PAIRS, decode_timeline
from air56_capture_archive import decode_v_probe
from prepare_air56_break_adc_timeline import BASE, OUT
from prepare_air56_scalar_ramp50 import ROOT, digest
from read_air56_lso_capture import decode_trip, download_pages, page_data
from verify_air56_adc_epoch import ADC1, ADC2
from verify_air56_capture_ack import cfg
from verify_air56_lso_timing_aspep import DWT, TIM1
from verify_air56_lso_uno_capture import DMA1, GPIOA

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"
RUN = BASE / "vf_dual_uw_50hz_20261213_134747_439396"
TIM2 = 0x40000000
TIM2_CNT, TIM2_SR, TIM2_CCR1 = TIM2 + 0x24, TIM2 + 0x10, TIM2 + 0x34
TIM1_SR, TIM1_BDTR = TIM1 + 0x10, TIM1 + 0x44
EXTI = 0x40010400
EXTI_PR1 = EXTI + 0x14
DMA_CH3 = DMA1 + 0x30
DMAMUX = 0x40020800
RG0 = DMAMUX + 0x100
RGS = DMAMUX + 0x140
SD = 1 << 6
BIF = 1 << 7
MOE = 1 << 15
SYMBOLS = {311: "air56_timeline_event_page", 312: "air56_timeline_last", 313: "air56_timeline_previous"}


def original_capture():
    capture = RUN / "capture"
    receipt = json.loads((capture / "archive_receipt.json").read_text())
    bundle = capture / "capture_pages.zip"
    assert receipt["native_confirmed"] and digest(bundle) == receipt["archive_sha256"]
    epoch = receipt["start_ms"]
    with zipfile.ZipFile(bundle) as archive:
        def page(index):
            return page_data(archive.read(f"page_{index:03}.bin"), index, epoch & 65535)[1]

        assert archive.testzip() is None
        trip = decode_trip(page(257) + page(258), epoch)
        repeat = decode_v_probe(page(309), epoch)
    assert trip["sampling_sector"] == 1 and repeat["same_frame_overcurrent"]
    assert trip["timer_at_fault_handler"]["sr"] & BIF
    return trip, repeat


def start_capture(*, occupied=False, at_bootstrap=False):
    scalar.ELF, scalar.PAIR = ELF, PAIR
    link = scalar.setup(3)
    fw, s = link.fw, link.s
    bdtr = fw.get(TIM1_BDTR)
    pins = bytes(fw.cpu.mem_read(GPIOA, 0x28))
    uart_dma = fw.words(DMA1 + 0x1C, 4)
    if occupied:
        fw.put(DMA_CH3, 0x81)
        assert link.send(3, 1, struct.pack("<I", 50000))[1][31] == 1
        assert not fw.get(s["air56_timeline_armed"], "B")
        assert fw.get(DMA_CH3) == 0x81 and fw.get(RG0) == 0 and not fw.get(EXTI) & SD
        assert fw.get(TIM1_BDTR) == bdtr
        return link
    assert link.send(3, 1, struct.pack("<I", 50000))[1][31] == 1
    assert fw.get(s["air56_timeline_armed"], "B")
    assert fw.get(TIM1_BDTR) == bdtr and fw.get(TIM1 + 0x0C) & BIF
    assert bytes(fw.cpu.mem_read(GPIOA, 0x28)) == pins and fw.words(DMA1 + 0x1C, 4)[2:] == uart_dma[2:]
    assert fw.get(TIM2 + 0x08) == 0 and fw.get(TIM2 + 0x18) == 3
    assert fw.get(TIM2 + 0x0C) == 0 and fw.get(TIM2 + 0x20) == 1
    assert fw.get(TIM2 + 0x28) == 0 and fw.get(TIM2 + 0x2C) == 0xffffffff
    assert fw.get(EXTI) & SD and fw.get(EXTI + 0x0C) & SD and not fw.get(EXTI + 8) & SD
    assert fw.get(DMAMUX + 8) == 1
    if PAIR in SD_EDGES_PAIRS:
        assert fw.get(RG0) == 0x50006 and fw.get(RG0 + 4) == 0x30006
        assert fw.get(DMAMUX + 12) == 2
        assert fw.words(DMA_CH3 + 20, 4) == (0xA01, 1, TIM2_CNT, s["air56_timeline_sd_rise"])
        assert 0x20000000 <= s["air56_timeline_sd_rise"] < 0x20005800
        assert s["air56_timeline_sd_rise"] != s["air56_timeline_sd_dma"]
    else:
        assert fw.get(RG0) == 0x30006
    assert fw.words(DMA_CH3, 4) == (0xA01, 1, TIM2_CNT, s["air56_timeline_sd_dma"])
    assert 0x20000000 <= s["air56_timeline_sd_dma"] < 0x20008000
    assert not (fw.get(0xE000E100) & (1 << 23))
    fw.put(EXTI_PR1, 0)  # Hardware cleared the pending bit at arm.
    link.emulate_running()
    foc, observer = s["FOCVars"], s["ACIM_LSO_Component_M1"]
    fw.put(s["pACIM_LSO"], observer)
    fw.put(observer + 36, foc)
    fw.put(s["pSTC"], s["SpeednTorqCtrlM1"])
    fw.put(link.mc + 4, foc)
    fw.call("ACIM_LSO_Init", observer, s["BusVoltageSensor_M1"])
    fw.call("PID_HandleInit", s["PIDSpeedHandle_M1"])
    fw.call("STC_Init", s["SpeednTorqCtrlM1"], s["PIDSpeedHandle_M1"], observer)
    fw.cpu.mem_map(ADC1, 0x1000)
    fw.put(s["pwmcHandle"], s["PWM_Handle_M1"])
    if at_bootstrap:
        fw.put(link.mc + 25, 16, "B")
        fw.put(TIM1 + 0x2C, 5312)
        fw.put(TIM1_BDTR, fw.get(TIM1_BDTR) & ~MOE)
        fw.call("R3_2_TurnOnLowSides", s["PWM_Handle_M1"], 0)
        assert fw.get(TIM1_BDTR) & MOE
        return link
    switch_on = s["R3_2_SwitchOnPWM"] & ~1
    fw.cpu.hook_add(UC_HOOK_CODE, link.stub, user_data="Output fixture", begin=switch_on, end=switch_on)
    fw.put(link.mc + 25, 16, "B")
    fw.call("TSK_MediumFrequencyTaskM1")
    assert fw.get(link.mc + 25, "B") == 4
    fw.put(TIM1_BDTR, fw.get(TIM1_BDTR) | MOE)
    fw.put(s["air56_vf_millihz"], 16080, "H")
    return link


def inject_break_irq(link, tick, *, real_scheduler=False):
    """Unicorn only. Model hardware disabling the outputs before ISR entry."""
    fw = link.fw
    fw.put(TIM1_SR, 0x5E | BIF)
    fw.put(TIM1_BDTR, fw.get(TIM1_BDTR) & ~MOE)
    fw.put(TIM2_CNT, tick & 0xFFFFFFFF)
    scheduler = link.s["MC_Scheduler"] & ~1
    if not real_scheduler:
        stop = fw.cpu.hook_add(UC_HOOK_CODE, link.stub, user_data="Scheduler fixture",
                               begin=scheduler, end=scheduler)
    writes = []

    def before_read(cpu, access, addr, size, value, user_data):
        if writes:
            fw.put(TIM1_SR, writes[-1])

    def before_write(cpu, access, addr, size, value, user_data):
        writes.append(fw.get(TIM1_SR) & value)

    wr = fw.cpu.hook_add(UC_HOOK_MEM_WRITE, before_write, begin=TIM1_SR, end=TIM1_SR)
    rd = fw.cpu.hook_add(UC_HOOK_MEM_READ, before_read, begin=TIM1_SR, end=TIM1_SR)
    try:
        fw.call("TIM1_BRK_TIM15_IRQHandler")
    finally:
        if not real_scheduler:
            fw.cpu.hook_del(stop)
        for hook in (wr, rd):
            fw.cpu.hook_del(hook)
    assert writes and not fw.get(TIM1_SR) & BIF


def replay(trip, repeat, scenario, *, return_after_ticks=None, post_trip_frame=False):
    link = start_capture()
    fw, s = link.fw, link.s
    pwm = s["PWM_Handle_M1"]
    sector = trip["sampling_sector"]
    u, _, w = trip["offset_counts"]
    v1, v2 = repeat["zero_v"]
    for location, value in zip((0x88, 0x8c, 0x90, 0xa4), (u, v2, w, v1)):
        fw.put(pwm + location, value)
    frozen_irq = None

    def frame(tick, first, second, *, bif=False, overcapture=False):
        fw.put(pwm + 0x7a, sector - 1, "B")
        for offset, compare in enumerate(trip["timer_at_fault_handler"]["ccr"]):
            fw.put(TIM1 + 0x34 + 4 * offset, compare)
        fw.put(TIM1 + 0x24, trip["timer_at_adc_read"]["cnt"])
        fw.put(TIM1 + 0x2C, trip["timer_at_fault_handler"]["arr"])
        fw.put(TIM1_SR, 0x5E | (BIF if bif else 0))
        fw.put(TIM2_SR, 2 | (0x200 if overcapture else 0))
        fw.put(TIM2_CCR1, tick & 0xFFFFFFFF)
        fw.put(TIM2_CNT, (tick + 365) & 0xFFFFFFFF)
        for adc, code, duplicate in zip((ADC1, ADC2), first, second):
            fw.put(adc + 0x4C, 0)
            fw.put(adc + 0x80, code)
            fw.put(adc + 0x84, duplicate)
            fw.put(adc, 0x40)
        fw.put(s["air56_current_probe_frame"], 1, "B")
        fw.put(DWT, fw.get(DWT) + 10624)
        fw.put(s["air56_adc_stamp"], fw.get(DWT) - 296)
        fw.call("ADC1_2_IRQHandler")

    def sd_fall(tick):
        fw.put(EXTI_PR1, SD)
        fw.put(GPIOA + 0x10, 0)
        fw.put(DMA1, 1 << 9)  # Software emulation of one peripheral-to-memory DMA beat.
        fw.put(DMA_CH3 + 4, 0)
        fw.put(s["air56_timeline_sd_dma"], tick & 0xFFFFFFFF)

    trigger = 0xFFFFFF00 if scenario == "wrap_adc_first" else 40000
    nominal_first = [repeat["v_by_adc"][1] + repeat["zero_v"][0] - repeat["zero_v"][1], 33024]
    original_rank2 = [nominal_first[0], repeat["v_by_adc"][1]]
    frame(trigger - 10624, nominal_first, original_rank2)
    assert fw.get(TIM1_BDTR) & MOE and not fw.get(link.trace + 28), (
        hex(fw.get(TIM1_BDTR)), fw.get(link.trace + 28), nominal_first, trip["offset_counts"])
    if scenario == "break_first":
        sd_fall(trigger - 300)
        inject_break_irq(link, trigger - 220)
        frozen_irq = trigger - 220
    if scenario == "overlap":
        sd_fall(trigger + 130)
        fw.put(TIM1_BDTR, fw.get(TIM1_BDTR) & ~MOE)
    frame(trigger, trip["jdr1"], original_rank2, bif=scenario == "overlap",
          overcapture=scenario == "overcapture")
    assert fw.get(link.trace + 28) == 64 and not fw.get(TIM1_BDTR) & MOE
    if post_trip_frame:
        assert scenario == "adc_only"
        frame(trigger + 10624, nominal_first, original_rank2)
        assert fw.get(link.trace + 28) == 64 and not fw.get(TIM1_BDTR) & MOE
    if scenario in ("adc_first", "wrap_adc_first", "overcapture"):
        sd_fall(trigger + 410)
    if scenario != "adc_only":
        inject_break_irq(link, trigger + 440)
    if return_after_ticks is not None:
        assert PAIR in SD_EDGES_PAIRS and scenario == "overlap"
        fw.put(GPIOA + 0x10, SD)
        fw.put(DMA1, fw.get(DMA1) | (1 << 13))
        fw.put(DMA_CH3 + 24, 0)
        fw.put(s["air56_timeline_sd_rise"], trigger + 130 + return_after_ticks)
        fw.put(TIM2_CNT, trigger + 130 + return_after_ticks + 340000)
    if scenario == "overcapture":
        fw.put(RGS, 1)
    link.send()
    fw.put(link.mc + 25, 0, "B")
    link.poll(3)
    assert not fw.get(s["air56_timeline_armed"], "B")
    assert fw.get(TIM2) == fw.get(RG0) == 0 and not fw.get(EXTI) & SD
    assert fw.get(TIM1 + 0x0C) & BIF
    epoch = fw.get(link.trace + 12)
    pages = {n: bytes(fw.cpu.mem_read(s[symbol], 32)) for n, symbol in SYMBOLS.items()}
    result = decode_timeline(pages, epoch)
    assert result["last_adc"]["rank1"]["jdr"] == list(trip["jdr1"])
    assert result["last_adc"]["rank2"]["jdr"] == original_rank2
    assert result["last_adc"]["rank2"]["phases"] == "UV" and result["last_adc"]["overcurrent"]
    assert result["previous_adc"]["rank1"]["jdr"] == nominal_first
    if frozen_irq is not None:
        assert result["break_first_irq_tick"] == frozen_irq
    return link, pages, result


def archive(link, pages, out, *, missing_page=313):
    key = struct.unpack_from("<I", cfg(link, 7, 290)[2], 31)[0]
    disconnected = True

    def rpc(path, body=None):
        if body is None:
            frames = link.send()
            return dict(fw_build=PAIR[0], mc_fw_build=PAIR[1], state="SAFE", pwm=0,
                        bp_status=frames[0][3], mc_age_ms=0, mc_lso_page_hex=frames[2].hex())
        _, command, value = body["cmd"].split()
        if command == "PAGE" and int(value) == missing_page and disconnected:
            raise ConnectionError(f"Page {missing_page} unavailable")
        cfg(link, 7 if command == "PAGE" else 8, int(value, 10 if command == "PAGE" else 16))

    try:
        download_pages(rpc, out)
    except ConnectionError:
        pass
    else:
        raise AssertionError(f"Page {missing_page} wasn't required")
    cfg(link, 8, key)
    assert not link.fw.get(link.s["air56_archived"], "B")
    disconnected = False
    download_pages(rpc, out, resume=True)
    assert link.fw.get(link.s["air56_archived"], "B")
    assert json.loads((out / "archive_receipt.json").read_text())["native_confirmed"]
    with zipfile.ZipFile(out / "capture_pages.zip") as bundle:
        for number, payload in pages.items():
            assert page_data(bundle.read(f"page_{number:03}.bin"), number)[1] == payload
    return json.loads((out / "break_adc_timeline.json").read_text())


def main():
    start_capture(occupied=True)
    trip, repeat = original_capture()
    expected_orders = {
        "break_first": ("break_before_captured_trigger", "unresolved"),
        "adc_first": ("adc_complete_before_bif_assertion", "unresolved"),
        "overlap": ("unresolved", "unresolved"),
        "wrap_adc_first": ("adc_complete_before_bif_assertion", "unresolved"),
        "overcapture": ("unresolved", "unresolved"),
        "adc_only": ("unresolved", "unresolved"),
    }
    results = {}
    for scenario, expected in expected_orders.items():
        link, pages, result = replay(trip, repeat, scenario)
        assert (result["break_order"], result["sd_order"]) == expected, (scenario, result)
        if scenario == "overlap":
            with tempfile.TemporaryDirectory() as folder:
                saved = archive(link, pages, Path(folder))
                assert saved == {**result, "primary_matches_trip_history": True}
        results[scenario] = result
    off.BASE, off.OUT, off.PAIR, off.ELF = BASE, OUT, PAIR, ELF
    off.main()
    path = OUT / "preserved_inputs_sha256.json"
    preserved = json.loads(path.read_text())
    for file in (*RUN.rglob("*"), BASE / "adc_break_coincidence_20261213.json"):
        if file.is_file():
            preserved[file.relative_to(ROOT).as_posix()] = digest(file)
    assert all(digest(ROOT / name) == expected for name, expected in preserved.items())
    path.write_text(json.dumps(preserved, indent=2) + "\n")
    report_path = OUT / "verification.json"
    report = json.loads(report_path.read_text())
    protection_files = ["Inc/air56_st_lso_limits.h", "Src/main.c"]
    for path in protection_files:
        assert digest(BASE / path) == digest(OUT / path), path
    report.update(timeline=results, archive_defers_ack_for_timeline=True, preserved_files=len(preserved),
                  existing_dma_owner_respected=True, protections_unchanged=True,
                  timeline_on_target_verified=False)
    report_path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({scenario: result["break_order"] for scenario, result in results.items()}))


if __name__ == "__main__":
    main()
