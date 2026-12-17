"""Verify the staggered V comparison on the compiled Nucleo IRQ and archive paths."""
import json
import struct
import tempfile
import zipfile
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ

import verify_air56_scalar_ramp50 as scalar
import verify_air56_trip_history as history
from air56_capture_archive import decode_v_probe
from prepare_air56_dual_v_adc import BASE, OUT, PAIR
from prepare_air56_scalar_ramp50 import ROOT, digest
from read_air56_lso_capture import download_pages
from verify_air56_adc_epoch import ADC1, ADC2, TIM_IRQ, fixture
from verify_air56_capture_ack import cfg
from verify_air56_lso_timing_aspep import DWT, Firmware, TIM1
from verify_air56_lso_uno_capture import UnoExchange

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"


def queue(sector, requested=True, strobe=5184, phase_compare=3137):
    link = fixture(ELF, PAIR)
    fw, s = link.fw, link.s
    pwm = s["PWM_Handle_M1"]
    # A preceding update establishes the normal rising-edge trigger polarity.
    for adc in (ADC1, ADC2):
        fw.put(adc, 0)
    fw.call(TIM_IRQ)
    request_flag = "air56_current_probe_requested" if "air56_current_probe_requested" in s else "air56_v_probe_requested"
    fw.put(s[request_flag], requested, "B")
    fw.put(pwm + 0x7a, sector - 1, "B")
    for offset, value in ((0x88, 33000), (0x8c, 33040), (0x90, 33000), (0xa4, 33047)):
        fw.put(pwm + offset, value)
    for offset, value in ((0x2c, 5312), (0x34, 2175), (0x38, 2889), (0x3c, phase_compare), (0x40, strobe)):
        fw.put(TIM1 + offset, value)
    for adc in (ADC1, ADC2):
        fw.put(adc, 0)
        fw.put(adc + 0x4c, 0)
    fw.call(TIM_IRQ)
    contexts = [fw.get(adc + 0x4c) for adc in (ADC1, ADC2)]
    return link, contexts


def verify_routing_and_trip():
    cases = []
    for sector, expected_first, expected_second in (
            (1, [7, 6], [1, 7]), (4, [1, 7], [7, 6]),
            (5, [1, 7], [7, 6]), (6, [7, 6], [1, 7])):
        link, contexts = queue(sector)
        assert [value & 3 for value in contexts] == [1, 1], (sector, contexts)
        assert [value >> 9 & 31 for value in contexts] == expected_first
        assert [value >> 15 & 31 for value in contexts] == expected_second
        fw, s = link.fw, link.s
        primary = [30688, 33000] if sector in (1, 6) else [33888, 30688]
        for adc, rank1, rank2 in zip((ADC1, ADC2), primary, (31856, 31696)):
            fw.put(adc + 0x4c, 0)
            fw.put(adc + 0x80, rank1)
            fw.put(adc + 0x84, rank2)
            fw.put(adc, 0x40)
        duplicate_reads = []

        def watch_duplicate(cpu, access, addr, size, value, user_data):
            if addr in (ADC1 + 0x84, ADC2 + 0x84):
                duplicate_reads.append(addr)
                assert not fw.get(TIM1 + 0x44) & 0x8000

        fw.cpu.hook_add(UC_HOOK_MEM_READ, watch_duplicate, begin=ADC1 + 0x84, end=ADC2 + 0x84)
        fw.put(DWT, fw.get(s["air56_adc_stamp"]) + 152)
        fw.call("ADC1_2_IRQHandler")
        assert not fw.get(TIM1 + 0x44) & 0x8000 and fw.get(link.trace + 28) == 64
        assert duplicate_reads == [(ADC2 if sector in (1, 6) else ADC1) + 0x84]
        raw = bytes(fw.cpu.mem_read(s["air56_v_probe"], 32))
        proof = decode_v_probe(raw, fw.get(link.trace + 12))
        assert proof["rank1"] == primary and proof["same_frame_overcurrent"]
        assert proof["v_by_adc"] == ([30688, 31696] if sector in (1, 6) else [31856, 30688])
        assert proof["zero_v"] == [33047, 33040] and proof["previous_eligible_v"] is None
        cases.append(proof)
    all_sectors = "air56_current_probe_frame" in link.s
    scenarios = [dict(sector=5, requested=False), dict(sector=5, phase_compare=4600),
                 dict(sector=5, strobe=5170)]
    if not all_sectors:
        scenarios.append(dict(sector=2))
    for scenario in scenarios:
        link, contexts = queue(**scenario)
        assert all(value and not (value & 3) for value in contexts), (scenario, contexts)
        flag = "air56_current_probe_frame" if all_sectors else "air56_v_probe_frame"
        assert not link.fw.get(link.s[flag], "B")
    return cases


def verify_archive(dest):
    link = UnoExchange(ELF, PAIR[1], caps=3)
    fw = link.fw
    link.qualify_link_and_bus()
    assert link.start()
    link.emulate_running()
    link.seed_rows()
    start = fw.get(link.trace + 12)
    raw = struct.pack("<4I7H2B", 0x31564D44, start, 152, (32000 << 16) | 33000,
                      32020, 32000, 31970, 31960, 33047, 33040, 5184, 5, 1)
    fw.cpu.mem_write(link.s["air56_v_probe"], raw)
    link.send()
    fw.put(link.mc + 25, 0, "B")

    def rpc(path, body=None):
        if body is None:
            frames = link.send()
            return dict(fw_build=PAIR[0], mc_fw_build=PAIR[1], state="SAFE", pwm=0,
                        bp_status=frames[0][3], mc_age_ms=0, mc_lso_page_hex=frames[2].hex())
        _, op, value = body["cmd"].split()
        cfg(link, 7 if op == "PAGE" else 8, int(value, 10 if op == "PAGE" else 16))

    download_pages(rpc, dest)
    with zipfile.ZipFile(dest / "capture_pages.zip") as archive:
        assert archive.read("page_309.bin")[7:39] == raw
    assert json.loads((dest / "v_adc_comparison.json").read_text()) == decode_v_probe(raw, start)
    return json.loads((dest / "archive_receipt.json").read_text())["native_confirmed"]


def main():
    cases = verify_routing_and_trip()
    with tempfile.TemporaryDirectory() as folder:
        assert verify_archive(Path(folder))
    scalar.ELF, scalar.OUT, scalar.PAIR = ELF, OUT, PAIR
    scalar.interlocks()
    scalar.ramp(5, 5000)
    scalar.ramp(50, 22000)
    assert scalar.web_admission()
    stack = history.nested(OUT, PAIR)
    assert stack["margin"] > 0 and not stack["tick_stores"]
    steps, lso = Firmware(ELF).off_dwt_fixture()
    assert len(steps) == len(lso) == 64
    assert digest(BASE / "Inc/air56_st_lso_limits.h") == digest(OUT / "Inc/air56_st_lso_limits.h")
    saved = json.loads((BASE / "preserved_inputs_sha256.json").read_text())
    for pattern in ("vf_50hz_*", "vf_short_5hz_*"):
        for folder in BASE.glob(pattern):
            for path in folder.rglob("*"):
                if path.is_file():
                    saved[path.relative_to(ROOT).as_posix()] = digest(path)
    for name, value in saved.items():
        assert digest(ROOT / name) == value, name
    (OUT / "preserved_inputs_sha256.json").write_text(json.dumps(saved, indent=2) + "\n")
    report = dict(passed=True, pair=PAIR, current_limit_A=1.35, DWT_limit=4000,
                  ADC_age_limit_us=2000, hardware_tests=False, hardware_commands=0,
                  pc_fixture_cases=len(steps),
                  fixture_instruction_max=max(steps), nested=stack, injected_irq_trips=cases,
                  wire_archive_confirmed=True, preserved_files=len(saved),
                  images_sha256={f.name: digest(f) for f in (OUT / "image").iterdir()},
                  web_hmi_sha256=digest(OUT / "web_hmi/server.py"))
    (OUT / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
