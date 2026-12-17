"""Exercise retention and UART download of Break history in the candidate ELF."""
import csv
import json
import struct
import tempfile
from pathlib import Path

import verify_air56_break_adc_timeline as timeline
import verify_air56_probe_freeze as faults
import verify_air56_timing_pair as timing
from prepare_air56_break_history import BREAK_HISTORY_PAIR, OUT
from prepare_air56_scalar_ramp50 import digest

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"


def break_only():
    link = timeline.start_capture()
    fw, symbols = link.fw, link.s
    pwm = symbols["PWM_Handle_M1"]
    history = symbols["air56_history"]
    sector = 1
    for pos in (0x88, 0x8c, 0x90, 0xa4):
        fw.put(pwm + pos, 33104)
    fw.put(timeline.TIM1 + 0x2c, 5312)

    def convert(i):
        tick = i * 10624
        fw.put(pwm + 0x7a, sector - 1, "B")
        for idx, value in enumerate((2200+i, 2100, 3400, 5184)):
            fw.put(timeline.TIM1 + 0x34 + 4*idx, value)
        fw.put(timeline.TIM1 + 0x24, 5090)
        fw.put(timeline.TIM2_SR, 2)
        fw.put(timeline.TIM2_CCR1, tick)
        fw.put(timeline.TIM2_CNT, tick + 365)
        for adc, code in ((timeline.ADC1, 33104 - (i % 5)*16), (timeline.ADC2, 33104)):
            fw.put(adc + 0x4c, 0)
            fw.put(adc + 0x80, code)
            fw.put(adc + 0x84, 33104)
            fw.put(adc, 0x40)
        fw.put(symbols["air56_current_probe_frame"], 0, "B")
        fw.put(timeline.DWT, fw.get(timeline.DWT) + 10624)
        fw.put(symbols["air56_adc_stamp"], fw.get(timeline.DWT) - 296)
        fw.call("ADC1_2_IRQHandler")

    for i in range(1, 19):
        convert(i)
    assert fw.get(history) == 18 and fw.get(timeline.TIM1_BDTR) & timeline.MOE
    before = bytes(fw.cpu.mem_read(history, 4 + 16 * 32))
    fw.put(timeline.GPIOA + 0x10, 0)
    timeline.inject_break_irq(link, 18*10624+700)
    assert not fw.get(timeline.TIM1_BDTR) & timeline.MOE
    convert(19)
    assert bytes(fw.cpu.mem_read(history, len(before))) == before
    assert not fw.get(symbols["air56_trip_saved"], "B")
    link.send()
    fw.put(link.mc + 25, 0, "B")
    link.poll(3)
    assert not fw.get(symbols["air56_timeline_armed"], "B")
    epoch = fw.get(link.trace + 12)
    manifest = timeline.cfg(link, 7, 290)[2]
    _, _, _, _, lower, upper, _, _ = struct.unpack_from("<8I", manifest, 7)
    assert lower & 3 == 0 and upper & (0xffff << 4) == (0xffff << 4)
    with tempfile.TemporaryDirectory() as work:
        path = Path(work)
        evidence = timeline.archive(link, {}, path, missing_page=300)
        assert evidence["start_ms"] == epoch and evidence["break_first_irq_tick"] is not None
        assert not (path / "adc_trip_history.csv").exists()
        with (path / "adc_break_history.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        assert [int(r["sequence"]) for r in rows] == list(range(3,19))
        assert [int(r["ccr_u"]) for r in rows] == [2200+i for i in range(3,19)]
        assert all(r["sector"] == "1" and int(r["ccr_sample"]) == 5184 for r in rows)
    return dict(preceding_frames=len(rows), first_sequence=3, last_sequence=18,
                retention_after_moe_clear=True, rejects_ack_without_all_history=True)


def main():
    assert __debug__
    timeline.ELF, timeline.PAIR = ELF, BREAK_HISTORY_PAIR
    timing.ELF, timing.PAIR = ELF, BREAK_HISTORY_PAIR
    evidence = break_only()
    # Re-run all historical software-trip histories through the same candidate.
    replays = timing.replay_all()
    assert len(replays) == 7 and all(r["stop_frame"] == 16 and r["outputs_off"] for r in replays.values())
    faults.PAIR = BREAK_HISTORY_PAIR
    masks = faults.verify_fault_sources(ELF, 0x400)
    assert masks == {"break_only": "0x400", "adc_only": "0x40", "overlap": "0x440"}
    report = dict(pair=BREAK_HISTORY_PAIR, elf_sha256=digest(ELF), break_only=evidence,
                  fault_masks=masks, software_trips=replays, hardware_commands=0)
    (OUT / "pc_verification.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
