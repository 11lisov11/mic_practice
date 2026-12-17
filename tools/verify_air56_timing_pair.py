"""Verify the paired diagnostic candidate on a PC, without hardware access."""
import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

import verify_air56_live_faults as live
import verify_air56_regular_adc_slot as regular
import verify_air56_break_adc_timeline as tl
from air56_capture_archive import decode_trip_history
from air56_release_guard import check_report
from audit_air56_powered_captures import inspect_run, page_data
from prepare_air56_timing_pair import (OUT, BASE, RELEASE, PAIR, ROOT, ELF, UNO,
                                       UI, diag, digest, fingerprint, versioned)
from verify_air56_regular_wait import survey, reject_races
from verify_air56_lso_timing_aspep import SYSTICK_VAL, test_ccm_startup
from verify_air56_lease_stack import nested
from web_hmi_command_guard_selftest import load_server_module


def artifacts():
    pre = json.loads((OUT/"prebuild.json").read_bytes())
    assert pre["pair"] == list(PAIR) and pre["inputs"] == fingerprint()
    build = OUT/"build/uno"
    manifest = json.loads((build/"unoq_mcsdk_scalar.build-manifest.json").read_text(encoding="utf-8-sig"))
    assert manifest["firmware_build_id"] == PAIR[0] and manifest["rpc_schema_version"] == 3
    assert "921600" in manifest["transport"]
    for item in manifest["artifacts"]:
        assert digest(build/item["file"]) == item["sha256"].lower()
    assert json.loads((build/"llext-check.json").read_text(encoding="utf-8-sig"))["pass"]
    assert digest(build/manifest["flash_artifact"]) == digest(OUT/"image"/UNO)
    old = json.loads((RELEASE/"verification.json").read_bytes())
    check_report(old, (2026121503, 2026121502), RELEASE)
    images = {name:digest(OUT/"image"/name) for name in old["images_sha256"]}
    assert all(v != old["images_sha256"][k] for k,v in images.items())
    for name in ("Inc/air56_st_lso_limits.h", "Src/main.c", "Src/mc_config.c"):
        assert digest(OUT/name) == digest(BASE/name)
    def ram(path):
        text = (path/"build_uno.log").read_text(errors="replace")
        return int(re.search(r"Global variables use (\d+) bytes", text)[1])
    assert ram(OUT) <= ram(RELEASE)
    return dict(inputs=pre["inputs"], images_sha256=images, uno_globals_bytes=ram(OUT),
                web_hmi_sha256=digest(OUT/"web_hmi/server.py"))


def replay_run(path, epoch, native=None):
    """Feed all sixteen archived rank-1 samples through the compiled ADC ISR."""
    with zipfile.ZipFile(path) as archive:
        packets = {n:archive.read(n) for n in archive.namelist() if n.startswith("page_")}
    history = {i:page_data(packets[f"page_{i:03}.bin"], i, epoch & 65535)[1] for i in range(293,309)}
    trip, rows = decode_trip_history(packets, history, epoch)
    link = tl.start_capture()
    fw, s = link.fw, link.s
    pwm = s["PWM_Handle_M1"]
    from air56_trip_timing import replay_offsets
    u, v, w = replay_offsets(native, trip, rows)
    for pos, zero in zip((0x88, 0x8c, 0x90, 0xa4), (u, v, w, v)):
        fw.put(pwm+pos, zero)
    # Inject a known alternation of wait markers and SysTick phases. These
    # signals were absent on historical boards and are not measurements.
    for i, row in enumerate(rows):
        fw.put(s["air56_regular_waiting"], i % 2)
        fw.put(SYSTICK_VAL, (84999-i*10624) % 85000)
        fw.put(pwm+0x7a, row["sector"]-1, "B")
        for n, label in enumerate(("ccr_u","ccr_v","ccr_w","ccr_sample")):
            fw.put(tl.TIM1+0x34+4*n, row[label])
        fw.put(tl.TIM1, 0x131 if row["down"] else 0x121)
        fw.put(tl.TIM1+0x24, row["cnt"])
        fw.put(tl.TIM1+0x2c, 5312)
        fw.put(tl.TIM1_SR, 0x5e)
        for adc, code in ((tl.ADC1,row["adc1"]), (tl.ADC2,row["adc2"])):
            fw.put(adc+0x4c, 0)
            fw.put(adc+0x80, code)
            fw.put(adc, 0x40)
        fw.put(s["air56_current_probe_frame"], 0, "B")
        fw.put(tl.DWT, fw.get(tl.DWT)+10624)
        fw.put(s["air56_adc_stamp"], fw.get(tl.DWT)-296)
        fw.call("ADC1_2_IRQHandler")
        assert bool(fw.get(tl.TIM1_BDTR) & tl.MOE) == (i < 15), (path, i)
        assert fw.get(link.trace+28) == (0 if i < 15 else 64)
    link.send()
    fw.put(link.mc+25, 0, "B")
    link.poll(3)
    pages = {n:bytes(fw.cpu.mem_read(s[sym],32)) for n,sym in tl.SYMBOLS.items()}
    pages[315] = bytes(fw.cpu.mem_read(s["air56_timeline_edges"],32))
    with tempfile.TemporaryDirectory() as work:
        out = Path(work)
        tl.archive(link, pages, out, missing_page=315)
        timing = json.loads((out/"adc_trip_timing.json").read_bytes())
        assert timing["state"] == "comparable" and timing["cnt"] == [r["cnt"] for r in rows]
        tags = timing["history_write"]
        assert tags["regular_waiting"] == [bool(n%2) for n in range(16)]
        assert tags["systick_remaining_min_ticks"] == [((84999-n*10624)%85000)//8*8 for n in range(16)]
        assert timing["frames"] == 16
        import csv
        with (out/"adc_trip_history.csv").open(newline="") as stream:
            decoded = list(csv.DictReader(stream))
        assert all(int(item[key]) == orig[key] for orig,item in zip(rows, decoded, strict=True)
                   for key in ("adc1", "adc2", "sector", "ccr_sample", "ia", "ib"))
    return dict(frames=16, stop_frame=16, outputs_off=True, tag_roundtrip=True, tags_synthetic=True)


def replay_all():
    tl.ELF, tl.PAIR = ELF, PAIR
    result = {}
    for path in sorted((ROOT/"artifacts").glob("*/vf*2026121[23]_*/capture/capture_pages.zip")):
        run = inspect_run(path)
        if run["software_trip"]:
            epoch = json.loads((path.parent/"archive_receipt.json").read_bytes())["start_ms"]
            result[str(run["native"])] = dict(**replay_run(path, epoch, run["native"]), archive=run["archive_sha256"])
    assert len(result) == 7
    return result


def ui_tests():
    status = json.loads((RELEASE/"passive_status_20261215_195515/status0.json").read_bytes())
    web = load_server_module(OUT)
    assert web.air56_operator_profile(status)[0] is None
    new = json.loads(versioned(json.dumps(status)))
    assert not web._vbus_calibration_identity_matches(web._vbus_calibration_identity(status),
                                                       web._vbus_calibration_identity(new))
    assert not web.VBUS_HV_CALIBRATION_VALID
    assert all((OUT/"web_hmi"/n).read_bytes() == versioned((UI/"web_hmi"/n).read_bytes().decode()).encode()
               for n in ("server.py","static/index.html","static/app.js","static/style.css"))
    with tempfile.TemporaryDirectory() as work:
        fixture = Path(work)/"status.json"
        fixture.write_text(json.dumps(new))
        subprocess.run(["node",ROOT/"tests/air56_operator_ui.cjs", OUT/"web_hmi/static/app.js",fixture],check=True)


def verify():
    if not __debug__:
        raise RuntimeError("Enable validation assertions")
    metadata = artifacts()
    live.OUT, live.ELF, live.PAIR = OUT, ELF, PAIR
    diag.PAIR = regular.PAIR = PAIR
    regular.ELF = ELF
    ui_tests()
    print("Replaying all seven recorded software trips", flush=True)
    replay = replay_all()
    masks = diag.verify_fault_sources(ELF, 0x400)
    probe = diag.post_trip(ELF)
    assert probe["same_frame_overcurrent"] and probe["v_by_adc"] == tl.original_capture()[1]["v_by_adc"]
    stack = nested(OUT, PAIR)
    assert stack["margin"] > 0 and not stack["tick_stores"]
    waiting = survey(ELF)
    assert not waiting["cases_masked_in_injected_window"]
    supplement = dict(history_replays=replay, fault_masks=masks, first_probe=probe,
                      stack_fixture=stack, ccm_bytes=test_ccm_startup(ELF),
                      idle_fixture=diag.verify_idle_watch(ELF), wait_fixture=waiting,
                      rejected_races=reject_races(ELF), regular_slots=regular.test_regular())
    packet_tests = live.tests(OUT, candidate_sha256=metadata["images_sha256"][ELF.name])
    replay = live.host_suite()
    assert metadata == artifacts()
    report = dict(**metadata, **supplement, **replay, pair=list(PAIR), packet_tests=packet_tests,
                  passed=True, pc_only=True, installed=False, hardware_tests=False, hardware_commands=0,
                  current_limit_A=1.35, DWT_limit=4000, ADC_age_limit_us=2000, protections_unchanged=True,
                  calibration_transfer_authorized=False, ui_checks=True)
    check_report(report, PAIR, OUT)
    path = OUT/"pc_verification.json"
    content = json.dumps(report,indent=2,ensure_ascii=False)+"\n"
    if path.exists():
        assert path.read_text(encoding="utf-8") == content
    else:
        with path.open("x", encoding="utf-8") as file:
            file.write(content)
    print("Verified offline", PAIR, masks)


if __name__ == "__main__":
    verify()
