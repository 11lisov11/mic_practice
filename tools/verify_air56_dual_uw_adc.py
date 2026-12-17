"""Reproduce the recorded U/W fault through compiled TIM1, ADC and archive paths."""
import csv
import json
import struct
import tempfile
import zipfile
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ

import verify_air56_dual_v_adc as dual
import verify_air56_regular_adc_slot as regular
import verify_air56_scalar_ramp50 as scalar
import verify_air56_trip_history as history
import verify_air56_vf_reference as reference
from air56_capture_archive import decode_uw_probe
from prepare_air56_dual_uw_adc import BASE, OUT, PAIR
from prepare_air56_scalar_ramp50 import ROOT, digest
from read_air56_lso_capture import download_pages, page_data
from verify_air56_adc_epoch import ADC1, ADC2, TIM_IRQ, fixture
from verify_air56_capture_ack import cfg
from verify_air56_lso_timing_aspep import DWT, Firmware, TIM1

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"
RUN = BASE / "vf_reference_50hz_20261212_222319_856541"


def replay(sector, before, crossing, offsets):
    link = fixture(ELF, PAIR)
    fw, s = link.fw, link.s
    pwm = s["PWM_Handle_M1"]

    def switch_on(cpu, address, size, user_data):
        fw.put(TIM1 + 0x44, fw.get(TIM1 + 0x44) | 0x8000)
        link.stub(cpu, address, size, "Register fixture")

    entry = s["R3_2_SwitchOnPWM"] & ~1
    fw.cpu.hook_add(UC_HOOK_CODE, switch_on, begin=entry, end=entry)
    fw.put(link.mc + 25, 16, "B")
    fw.call("TSK_MediumFrequencyTaskM1")
    assert fw.get(link.mc + 25, "B") == 4
    fw.put(s["air56_long_scalar"], 1, "B")
    fw.put(s["air56_vf_millihz"], 17100, "H")
    for offset, value in zip((0x88, 0x8c, 0x90), offsets):
        fw.put(pwm + offset, value)
    for adc in (ADC1, ADC2):
        fw.put(adc, 0)
    fw.call(TIM_IRQ)  # prime the trigger polarity

    def frame(original, duplicate, row):
        fw.put(pwm + 0x7a, sector - 1, "B")
        for i, n in enumerate(("ccr_u", "ccr_v", "ccr_w", "ccr_sample")):
            fw.put(TIM1 + 0x34 + 4*i, int(row[n]))
        fw.put(TIM1 + 0x2c, 5312)
        fw.put(TIM1 + 0x24, int(row["cnt"]))
        for adc in (ADC1, ADC2):
            fw.put(adc, 0)
            fw.put(adc + 0x4c, 0)
        fw.put(s["air56_current_probe_requested"], 1, "B")
        fw.call(TIM_IRQ)
        for adc, channel in zip((ADC1, ADC2), (1, 6)):
            context = fw.get(adc + 0x4c)
            assert context & 3 == 1
            assert context >> 9 & 31 == context >> 15 & 31 == channel
        for adc, rank1, rank2 in zip((ADC1, ADC2), original, duplicate):
            fw.put(adc + 0x4c, 0)
            fw.put(adc + 0x80, rank1)
            fw.put(adc + 0x84, rank2)
            fw.put(adc, 0x40)
        fw.put(DWT, fw.get(s["air56_adc_stamp"]) + 296)
        fw.call("ADC1_2_IRQHandler")
        raw = bytes(fw.cpu.mem_read(s["air56_uw_probe"], 32))
        return raw, decode_uw_probe(raw, fw.get(link.trace + 12))

    before_pair = [int(before[key]) for key in ("adc1", "adc2")]
    trip_pair = [int(crossing[key]) for key in ("adc1", "adc2")]
    _, early = frame(before_pair, trip_pair, before)
    assert fw.get(TIM1 + 0x44) & 0x8000 and not fw.get(link.trace + 28)
    assert early["rank1"] == before_pair and early["rank2"] == trip_pair
    assert not early["same_frame_overcurrent"] and early["previous_eligible_rank2"] is None

    watched = []

    def read_duplicate(cpu, access, addr, size, value, user_data):
        if addr in (ADC1 + 0x84, ADC2 + 0x84):
            watched.append(addr)
            assert not fw.get(TIM1 + 0x44) & 0x8000

    fw.cpu.hook_add(UC_HOOK_MEM_READ, read_duplicate, begin=ADC1 + 0x84, end=ADC2 + 0x84)
    fw.put(DWT, fw.get(DWT) + 10624)
    raw, fault = frame(trip_pair, before_pair, crossing)
    assert watched == [ADC1 + 0x84, ADC2 + 0x84]
    assert not fw.get(TIM1 + 0x44) & 0x8000 and fw.get(link.trace + 28) == 64
    assert fault["same_frame_overcurrent"] and fault["sector"] == sector
    assert fault["rank1"] == trip_pair and fault["rank2"] == before_pair
    assert fault["previous_eligible_rank2"] == trip_pair and fault["zero"] == [offsets[0], offsets[2]]
    return link, raw, fault


def archive_trip(link, raw, expected, dest):
    link.send()
    link.fw.put(link.mc + 25, 0, "B")
    key = struct.unpack_from("<I", cfg(link, 7, 290)[2], 31)[0]
    interrupted = True

    def rpc(path, body=None):
        if body is None:
            frames = link.send()
            return dict(fw_build=PAIR[0], mc_fw_build=PAIR[1], state="SAFE", pwm=0,
                        bp_status=frames[0][3], mc_age_ms=0, mc_lso_page_hex=frames[2].hex())
        _, op, value = body["cmd"].split()
        if interrupted and op == "PAGE" and value == "310":
            raise ConnectionError("Interrupted before repeated U/W page")
        cfg(link, 7 if op == "PAGE" else 8, int(value, 10 if op == "PAGE" else 16))

    try:
        download_pages(rpc, dest)
    except ConnectionError:
        pass
    else:
        raise AssertionError("The U/W page was not requested")
    cfg(link, 8, key)
    manifest = page_data(cfg(link, 7, 290)[2], 290)[1]
    assert struct.unpack_from("<I", manifest, 28)[0] == 0
    interrupted = False
    download_pages(rpc, dest, resume=True)
    receipt = json.loads((dest / "archive_receipt.json").read_text())
    assert receipt["native_confirmed"]
    with zipfile.ZipFile(dest / "capture_pages.zip") as z:
        assert z.read("page_310.bin")[7:39] == raw
    assert json.loads((dest / "uw_adc_comparison.json").read_text()) == expected


def main():
    dual.ELF, dual.PAIR = ELF, PAIR
    regular.ELF, regular.PAIR = ELF, PAIR
    reference.ELF, reference.PAIR = ELF, PAIR
    scalar.ELF, scalar.OUT, scalar.PAIR = ELF, OUT, PAIR
    v_sectors = dual.verify_routing_and_trip()
    reference.early_capture_gate()
    with (RUN / "capture/adc_trip_history.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    trip = json.loads((RUN / "report.json").read_text())["first_overcurrent"]
    assert trip["jdr1"] == [int(rows[-1][k]) for k in ("adc1", "adc2")]
    repeated = []
    for sector in (2, 3):
        link, raw, record = replay(sector, *rows[-2:], trip["offset_counts"])
        repeated.append(record)
        with tempfile.TemporaryDirectory() as folder:
            archive_trip(link, raw, record, Path(folder))
    scalar.interlocks()
    scalar.ramp(5, 5000)
    scalar.ramp(50, 22000, reference.archived_peak)
    assert scalar.web_admission() and regular.check_safety_timeout()
    stack = history.nested(OUT, PAIR)
    assert stack["margin"] > 0 and not stack["tick_stores"]
    instructions, lso = Firmware(ELF).off_dwt_fixture()
    assert len(instructions) == len(lso) == 64
    assert digest(BASE / "Inc/air56_st_lso_limits.h") == digest(OUT / "Inc/air56_st_lso_limits.h")
    saved = json.loads((BASE / "preserved_inputs_sha256.json").read_text())
    for path in (RUN, BASE / "hardware_install_r1"):
        for file in path.rglob("*"):
            if file.is_file():
                saved[file.relative_to(ROOT).as_posix()] = digest(file)
    for name, value in saved.items():
        assert digest(ROOT / name) == value, name
    (OUT / "preserved_inputs_sha256.json").write_text(json.dumps(saved, indent=2) + "\n")
    report = dict(passed=True, pair=PAIR, hardware_commands=0, hardware_tests=False,
                  DWT_limit=4000, ADC_age_limit_us=2000, current_limit_A=1.35,
                  archived_trip_replayed=True, held_archive_until_page_310=True,
                  v_comparison_sectors=len(v_sectors), repeated_uw_sectors=repeated,
                  fixture_cases=len(instructions), fixture_instruction_max=max(instructions),
                  nested=stack, preserved_files=len(saved),
                  images_sha256={f.name: digest(f) for f in (OUT / "image").iterdir()},
                  web_hmi_sha256=digest(OUT / "web_hmi/server.py"))
    (OUT / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
