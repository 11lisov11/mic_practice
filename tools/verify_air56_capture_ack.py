"""Exercise two runs of the compiled Nucleo firmware without resetting the MCU."""
import hashlib
import json
import struct
import tempfile
from pathlib import Path

from read_air56_lso_capture import crc32c, decode, download_pages, page_data
from verify_air56_lso_uno_capture import GPIOA, TIM1, TX, UnoExchange
from verify_air56_lso_timing_aspep import Firmware


ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / "artifacts/live_bench_20261123/air56_capture_ack"
PAIR = (2026120101, 2026120102)
ELF = STAGE / "image/ACIM-AIR56B2-LSO_FOC.elf"


def cfg(link, op, value):
    return link.send(8, 0, struct.pack("<BBIBB", op, 0, value, 1, 0xa6))


def test_busy(stuck):
    link = UnoExchange(ELF, PAIR[1], caps=3)
    fw = link.fw
    packet = bytearray(43)
    packet[:6] = bytes((0xaa, 0x55, 3, 0, 0, 0))
    struct.pack_into("<I", packet, 39, crc32c(packet[:39]))
    fw.put(TX + 4, 43)
    link.inject(packet)
    link.poll()
    assert fw.get(link.s["air56_uart_tail"], "H") == 0
    if stuck:
        for _ in range(4):
            link.poll()
        assert fw.get(link.s["air56_uart_diag"] + 28) == 64
    else:
        fw.put(TX + 4, 0)
        link.poll()
        assert fw.get(link.s["air56_uart_tail"], "H") == 43
        assert fw.get(TX + 4) >= 86 and not fw.get(link.s["air56_uart_diag"] + 28)
    assert not fw.get(TIM1 + 0x44) & 0x8000


def test_archive(out):
    link = UnoExchange(ELF, PAIR[1], caps=3)
    fw = link.fw
    link.qualify_link_and_bus()
    assert link.start()
    link.emulate_running()
    rows = link.seed_rows()
    epoch = fw.get(link.trace + 12)
    fw.cpu.mem_write(link.s["air56_shadow_gate"], struct.pack("<8I", epoch, 4, 0, 2, 1, 2, 0, 0))
    link.send()
    # Vendor stop dwell has elapsed in the simulated plant.
    fw.put(link.mc + 25, 0, "B")
    key = struct.unpack_from("<I", cfg(link, 7, 290)[2], 31)[0]
    archived = link.s["air56_archived"]
    frozen = bytes(fw.cpu.mem_read(link.trace, 88))
    cfg(link, 8, key)
    assert not fw.get(archived, "B")
    link.send()
    assert not link.start()
    assert bytes(fw.cpu.mem_read(link.trace, 88)) == frozen

    loss = "page"
    ack_count = 0
    def rpc(path, body=None):
        nonlocal loss, ack_count
        if path == "/api/status":
            frames = link.send()
            return dict(fw_build=PAIR[0], mc_fw_build=PAIR[1], state="SAFE",
                        pwm=0, bp_status=frames[0][3], mc_age_ms=0,
                        mc_lso_page_hex=frames[2].hex())
        _, op, value = body["cmd"].split()
        if op == "PAGE":
            if loss == "page" and value == "1":
                raise ConnectionError("page unavailable")
            cfg(link, 7, int(value))
        else:
            assert op == "SAVED" and (out / "capture_pages.zip").exists()
            cfg(link, 8, int(value, 16))
            ack_count += 1
            if loss == "ack":
                raise ConnectionError("acknowledgment reply lost")

    for failure in ("page", "ack"):
        loss = failure
        try:
            download_pages(rpc, out, resume=failure == "ack")
        except ConnectionError:
            pass
        else:
            raise AssertionError(failure)
        assert bool(fw.get(archived, "B")) == (failure == "ack")
        assert bytes(fw.cpu.mem_read(link.trace, 88)) == frozen
    loss = None
    raw = download_pages(rpc, out, resume=True)
    assert ack_count == 1 and raw[32:] == rows
    assert decode(raw)[0]["rows"] == 2
    assert json.loads((out / "shadow_gate.json").read_text())["longest_ms"] == 4
    cfg(link, 8, key)
    link.send()
    assert not link.start()  # delayed original DRIVE
    assert not fw.get(TIM1 + 0x44) & 0x8000
    drive = struct.pack("<II", 5000, key)
    link.send()
    fw.put(GPIOA + 0x10, 0)
    assert not link.send(6, 1, drive)[1][31]
    fw.put(GPIOA + 0x10, 64)
    link.send()
    assert link.send(6, 1, drive)[1][31]
    assert not fw.get(archived, "B") and fw.get(link.trace + 8) == 0
    link.emulate_running()
    for _ in range(300):
        link.poll()
    assert fw.get(link.trace + 20) == 3 and not fw.get(TIM1 + 0x44) & 0x8000
    second = cfg(link, 7, 290)[2]
    assert page_data(second, 290)[1][:28] != (out / "capture_identity.bin").read_bytes()
    cfg(link, 8, key)
    assert not fw.get(archived, "B")
    try:
        download_pages(rpc, out, resume=True)
    except ValueError as exc:
        assert "different capture" in str(exc)
    else:
        raise AssertionError("Reused directory for a different capture")
    return json.loads((out / "archive_receipt.json").read_text())


if __name__ == "__main__":
    for blocked in (False, True):
        test_busy(blocked)
    with tempfile.TemporaryDirectory() as tmp:
        archive = test_archive(Path(tmp))
    counts, _ = Firmware(ELF).off_dwt_fixture()
    assert len(counts) == 64 and max(counts) < 4000
    result = dict(pair=PAIR, native_elf_sha256=hashlib.sha256(ELF.read_bytes()).hexdigest(),
                  archive=archive, transient_tx_recovered=True, stuck_tx_fault=True,
                  offline_fixture_cases=len(counts), max_emulated_instructions=max(counts),
                  physical_DWT_measured=False, hardware_commands=0)
    (STAGE / "verification.json").write_text(json.dumps(result, indent=2))
    print(result)
