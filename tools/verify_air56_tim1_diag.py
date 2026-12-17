"""Exercise the compiled 1606 recorder and PC decoder without connecting to a board."""

import json
import struct
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

import verify_air56_cold_dwt as cold
from air56_break_adc_timeline import TIM1_DIAG_PAIR
from air56_tim1_capture import PAGES, parse
from prepare_air56_tim1_diag import (
    ELF,
    INC,
    OUT,
    PAIR,
    PRIOR,
    digest,
    fingerprint,
)
from read_air56_lso_capture import crc32c, decode, download_pages, page_data
from unicorn import UC_HOOK_MEM_WRITE
from verify_air56_lso_timing_aspep import TIM1, Firmware, test_ccm_startup
from verify_air56_lso_uno_capture import UnoExchange


def check_uart():
    with zipfile.ZipFile(OUT / "simulation_uart.zip") as z:
        packets = {int(n): z.read(n) for n in z.namelist()}
    data = {n: page_data(p, n)[1] for n, p in packets.items()}
    start = struct.unpack("<8I", data[290])[1]
    event = {n: data[n] for n in (*PAGES, *range(293, 309))}
    result = parse(event, start)
    assert (
        result["observed_frames"] == 80000
        and not result["missing_moe"]
        and not result["unexpected_ccer"]
    )
    assert len(result["rows"]) == 20 and all(
        row["moe"] and row["six_outputs"] and row["sd_high"] for row in result["rows"]
    )
    for r in result["rows"]:
        if r["carrier"] in (17600, 49600):
            # Same conversions and sectors as the independently stored observer row.
            index = 274 if r["carrier"] == 17600 else 282
            _, n, u, v, *_ = struct.unpack("<II5hH3f", data[index])
            from read_air56_lso_capture import AMP

            assert (
                n == r["carrier"]
                and u == round(r["IU_A"] / AMP)
                and v == round(r["IV_A"] / AMP)
            )
    assert len(parse({n: data[n] for n in PAGES}, start, True)["rows"]) == 4
    for bad in [
        {n: b for n, b in event.items() if n != 264},
        {**event, 293: bytes(32)},
        {**event, 262: bytes(32)},
    ]:
        try:
            parse(bad, start)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid run decoded")
    # Offline RPC stub consumes the exact frames emitted by the emulated Nucleo.
    last = 290
    ack = False

    def fake(url, body=None):
        nonlocal last, ack
        if body:
            cmd = body["cmd"]
            if cmd.startswith("LSO PAGE "):
                last = int(cmd.split()[-1])
            else:
                assert (
                    cmd == f"LSO SAVED {int.from_bytes(data[290][24:28], 'little'):08X}"
                )
                assert (dest / "capture_pages.zip").is_file() and (
                    dest / "tim1_adc.csv"
                ).is_file()
                last = 290
                reply = bytearray(packets[290])
                struct.pack_into("<I", reply, 35, 1)
                struct.pack_into("<I", reply, 39, crc32c(reply[:39]))
                packets[290] = bytes(reply)
                ack = True
        return dict(
            fw_build=PAIR[0],
            mc_fw_build=PAIR[1],
            linux_boot_id="simulation",
            run_id=1,
            hmi_hv_armed=0,
            hmi_hv_started=0,
            foc_experiment_flags=5,
            state="SAFE",
            pwm=0,
            bp_status=0,
            mc_age_ms=0,
            mc_lso_page_hex=packets[last].hex(),
        )

    for changed in (dict(linux_boot_id="reboot"), dict(run_id=2),
                    dict(foc_experiment_flags=3), dict(hmi_hv_armed=1),
                    dict(hmi_hv_started=1), dict(pwm=1), dict(mc_age_ms=300)):
        first = True

        def changing(url, body=None):
            nonlocal first
            assert url == "/api/status" and body is None
            response = fake(url)
            if not first:
                response.update(changed)
            first = False
            return response

        with tempfile.TemporaryDirectory() as temp:
            try:
                download_pages(changing, Path(temp), acknowledge=False)
            except RuntimeError:
                pass
            else:
                raise AssertionError(f"Unexpected download for {changed}")
    with tempfile.TemporaryDirectory() as temp:
        dest = Path(temp)
        frozen = download_pages(fake, dest, acknowledge=False)
        check = json.loads((dest / "archive_check.json").read_bytes())
        assert not ack and not check["native_ack_sent"] and not check["native_confirmed"]
        assert digest(dest / "capture_pages.zip") == check["archive_sha256"]
        assert not (dest / "archive_receipt.json").exists()
    with tempfile.TemporaryDirectory() as temp:
        dest = Path(temp)
        raw = download_pages(fake, dest)
        assert ack and raw == frozen and len(decode(raw)[1]) == 500
        for ext in ("csv", "json"):
            (OUT / ("SIMULATED_tim1_adc." + ext)).write_bytes(
                (dest / ("tim1_adc." + ext)).read_bytes()
            )
    return dict(
        pages=len(packets),
        records=len(result["rows"]),
        cross_checked=2,
        simulated_frames=result["observed_frames"],
    )


def check_record():
    f = Firmware(ELF)
    f.cpu.mem_map(0x48000000, 4096)
    s = f.sym
    base = s["air56_tim1_storage"]
    writes = []
    f.cpu.hook_add(
        UC_HOOK_MEM_WRITE,
        lambda cpu, access, addr, *args: writes.append(addr),
        begin=TIM1,
        end=TIM1 + 0x3E3,
    )
    costs = []
    for n in (1, 800, 1927, 1928):
        f.put(base + 8, n - 1)
        f.put(TIM1 + 0x44, 0x239BC72 if n != 1928 else 0x2393C72)
        f.put(TIM1 + 0x20, 0x555 if n != 1928 else 0x551)
        f.put(s["air56_trip_raw_pair"], 0x7FF08000)
        f.put(s["PWM_Handle_M1"] + 122, 4, "B")
        f.instructions = 0
        f.calculate_dwt = True
        f.call("AIR56_Tim1Observe")
        costs.append(f.instructions)
        f.calculate_dwt = False
    assert not writes and f.words(base + 8, 6) == (1928, 1, 1, 1928, 1, 1)
    assert f.get(base + 32 + 8) == 0x7FF08000 and f.get(base + 544 + 4) == 0x7FF08000
    return dict(tim1_writes=writes, instructions_only=costs)


def check_modes():
    for algorithm, hz in ((1, 5000), (1, 50000), (2, 5000)):
        link = UnoExchange(ELF, PAIR[1], 3)
        link.qualify_link_and_bus()
        if algorithm == 1:
            link.send(8, 0, struct.pack("<BBIBB", 3, algorithm, 0, 1, 0xA6))
        mode = 3 if algorithm == 1 else 6
        reply = link.send(mode, 1, struct.pack("<I", hz))
        assert reply[1][31] == 1, (algorithm, hz)
        f = link.fw
        assert f.get(link.s["air56_tim1_short"], "B") == int(
            algorithm == 1 and hz == 5000
        )
        link.emulate_running()
        for i in [262, 290, 293, 315]:
            frame = link.send(8, 0, struct.pack("<BBIBB", 7, 0, i, 1, 0xA6))
            assert len(frame) == 2
    return 3


def run():
    assert __debug__ and PAIR == TIM1_DIAG_PAIR
    assert {**fingerprint(OUT), INC: digest(OUT / INC)} == json.loads(
        (OUT / "prebuild.json").read_bytes()
    )
    r = dict(pair=PAIR, pc_only=True, hardware_cycles_verified=False)
    r["uart"] = check_uart()
    r["probe"] = check_record()
    r["modes"] = check_modes()
    r["ccm_code_bytes"] = test_ccm_startup(ELF)
    f = Firmware(ELF)
    r["ccm_free"] = 0x10002800 - f.sym["__air56_cpu_bss_end"]
    r["sram_headroom_after_linker_reserve"] = f.sym["_estack"] - f.sym["_end"] - 0x600
    assert min(r["ccm_free"], r["sram_headroom_after_linker_reserve"]) >= 0
    old, a = cold.profile(PRIOR)

    def image(path):
        f = Firmware(path)
        f.sym["air56_test_tim"] = f.sym["air56_tim1_storage"]
        return f

    with patch.object(cold, "Firmware", image):
        new, b = cold.profile(ELF)
    assert a == b
    r["off_comparisons"] = len(a)
    r["off_max_instructions"] = new["max_by_path"]
    r["images"] = {p.name: digest(p) for p in (OUT / "image").iterdir()}
    assert len(r["images"]) == 4
    print(r)
    (OUT / "diag_checks.json").write_text(json.dumps(r, indent=2))


if __name__ == "__main__":
    run()
