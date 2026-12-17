"""Mandatory host gate: actual 1502 ELF -> UV3 -> production C++ decoder -> both HMI parsers."""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from prepare_air56_live_faults import (
    BASE,
    OUT,
    PAIR,
    ROOT,
    UNO,
    HEADER,
    SKETCH,
    WEB,
    digest,
)
from verify_air56_lso_uno_capture import UnoExchange
from read_air56_lso_capture import crc32c
from web_hmi_command_guard_selftest import load_server_module

ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"


def packet(active, history, state=10, *, estop=False):
    q = UnoExchange(ELF, PAIR[1], 3)
    q.set_vbus(9 if active & 4 else 320)
    q.seq = 237
    q.fw.put(q.mc + 25, state, "B")
    q.fw.put(q.mc + 32, active, "H")
    q.fw.put(q.mc + 34, history, "H")
    if estop:
        q.fw.put(q.s["air56_estopped"], 1, "B")
    frame = q.send()[0]
    assert (
        len(frame) == 43
        and frame[4] == 237
        and int.from_bytes(frame[15:17], "little") == active
        and int.from_bytes(frame[27:29], "little") == history
    )
    return frame


def compiled(folder, work, frames):
    # Extract the actual receive checks, decoder call and both serializer blocks.
    ino = (folder / SKETCH).read_text(encoding="utf8")

    def part(a, b):
        i = ino.index(a)
        return ino[i : ino.index(b, i)]

    guard = part(
        "static bool nucleo_check_reply(const uint8_t *rx, bool require_sequence, uint8_t expected_sequence) {",
        "  const bool clear_ack",
    )
    decode = part(
        "  g_mc_diagnostics = decode_", "  if (g_mc_diagnostics.valid) g_bp_brake_q15"
    )
    text = part('  s += " mc_diag_valid=";', '  s += " bp_mode=";')
    array = part(
        "  mp_tx_int(g_mc_diagnostics.valid", "  mp_tx_int(1); // manual scalar"
    )
    header = HEADER if folder == OUT else "nucleo_fault_diagnostics.h"
    cpp = (
        r"""
#include <iostream>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
#include <string>
#include <cstdint>
#include "uart_v3_transport.h"
#include "HEADER"
constexpr int BP_VER=UV3_VERSION;
using std::string;
static NucleoFaultDiagnostics g_mc_diagnostics;
static bool g_bp_mcsdk_telemetry=true;
static uint32_t g_bp_fw_build=2026121502;
static string String(int n){return std::to_string(n);}
static void mp_tx_int(int n){std::cout<<" "<<n;}
GUARD
DECODE
return true;
}
int main(){
#ifdef _WIN32
 if (_setmode(_fileno(stdin), _O_BINARY) == -1) return 2;
#endif
 uint8_t data[UV3_FRAME];
 while (std::cin.read((char*)data,UV3_FRAME)){
  if(!nucleo_check_reply(data,true,237)){std::cout<<"rejected\n";continue;}
  string s;
  TEXT
  std::cout<<s<<"|";
  ARRAY
  std::cout<<"\n";
 }
}
""".replace("HEADER", header)
        .replace("g_bp_fw_build=2026121502;", f"g_bp_fw_build={PAIR[1]};")
        .replace("GUARD", guard)
        .replace("DECODE", decode)
        .replace("TEXT", text)
        .replace("ARRAY", array)
    )
    unit = work / (folder.name + ".cpp")
    unit.write_text(cpp)
    exe = unit.with_suffix(".exe")
    subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(folder / "UNOQ_MOTOR"),
            str(unit),
            "-o",
            str(exe),
        ],
        check=True,
    )
    for i in range(10):
        try:
            rows = (
                subprocess.check_output([str(exe)], input=b"".join(frames))
                .decode()
                .splitlines()
            )
            break
        except PermissionError:
            if i == 9:
                raise
            time.sleep(0.2)
    assert len(rows) == len(frames)
    return rows


def changed(raw, changes, seal=True):
    p = bytearray(raw)
    for i, x in changes.items():
        p[i] = x
    if seal:
        p[39:] = crc32c(p[:39]).to_bytes(4, "little")
    return bytes(p)


def verify_uart_and_mode_transition():
    """Run only on the emulated Nucleo. A fresh reply cannot clear a USART trip."""
    import struct
    from verify_air56_lso_uno_capture import TIM1, USART1

    vf = struct.pack("<BBIBB", 3, 1, 0, 1, 0xA6)
    for usart_error in (0, 1, 2, 4, 8):
        link = UnoExchange(ELF, PAIR[1], 3)
        fw = link.fw
        link.set_vbus(0)
        fw.put(link.mc + 25, 10, "B")  # FAULT_NOW
        fw.put(link.mc + 32, 0x00040004)  # active and occurred MC_UNDER_VOLT

        def expect(code, mode=0, flags=0, selected=2):
            reply = link.send(mode, flags, vf if mode == 8 else b"")
            assert reply[0][9] == code and reply[1][5] == selected
            assert not fw.get(TIM1 + 0x44) & 0x8000 and not fw.get(link.trace + 4)
            if code == 2:
                assert reply[0][38] == 4

        for _ in range(3):
            expect(5)
        if usart_error:
            fw.put(USART1 + 0x1C, usart_error)
            link.poll()
            fw.put(USART1 + 0x1C, 0)
        code = 2 if usart_error else 5
        for _ in range(4):
            expect(code)
        expect(code, mode=8)
        expect(code, flags=8)
        assert fw.get(link.mc + 32) == 0x00040004

        # Model only the return of bus voltage. Let MCSDK handle the transition.
        link.set_vbus(320)
        fw.put(link.mc + 32, 0, "H")
        fw.call("TSK_MediumFrequencyTaskM1")
        expect(code)
        assert fw.get(link.mc + 25, "B") == 11  # FAULT_OVER
        expect(code, mode=8)
        expect(0, flags=8)
        fw.call("TSK_MediumFrequencyTaskM1")
        expect(0)
        assert fw.get(link.mc + 25, "B") == 0  # IDLE
        expect(0, mode=8, selected=1)
        expect(0, selected=1)


def tests(hmi_root=None, *, candidate_sha256=None):
    from air56_break_adc_timeline import TIMING_PAIR, START_GUARD_PAIR, SMOOTH_VF_PAIR, COLD_DWT_PAIR, TIM1_PAIRS
    if PAIR in (TIMING_PAIR, START_GUARD_PAIR, SMOOTH_VF_PAIR, COLD_DWT_PAIR, *TIM1_PAIRS):
        assert candidate_sha256 and digest(ELF) == candidate_sha256
    else:
        assert candidate_sha256 is None
        assert digest(ELF) == json.loads((BASE / "verification.json").read_text())["images_sha256"][ELF.name]
    verify_uart_and_mode_transition()
    web = load_server_module(hmi_root or OUT)
    expected = [
        (4, 4, 10),
        (0, 4, 11),
        (0x40, 0x444, 10),
        (4, 0x404, 10),
        (0, 0, 1),
        (0x8000, 0x8000, 10),
    ]
    expected += [(v, v, 10) for v in (1, 2, 8, 16, 32, 128, 1024)]
    frames = [packet(*c) for c in expected]
    normal = frames[4]
    first = frames[0]
    estop = packet(0, 0, 1, estop=True)
    transport = changed(first, {9: 2, 37: 8, 38: 1})
    malformed = [
        changed(first, change)
        for change in (
            {11: 0x90},
            {11: 0xA0},
            {9: 0},
            {9: 6},
            {3: 0},
            {23: 0},
            {29: 1},
            {15: 0, 27: 0},
        )
    ] + [changed(normal, {27: 4})]
    bad = [
        changed(first, {15: 0}, False),
        changed(first, {4: 238}),
        changed(first, {0: 0}),
        changed(first, {2: 2}),
    ]
    with tempfile.TemporaryDirectory() as td:
        old = compiled(BASE, Path(td), [first])[0]
        assert "mc_diag_valid=0 " in old, (
            "negative control no longer reproduces the original bug"
        )
        rows = compiled(OUT, Path(td), frames + [estop, transport] + malformed + bad)
    assert rows[-len(bad) :] == ["rejected"] * len(bad)
    assert all(
        "mc_diag_valid=0 " in row
        for row in rows[-len(bad) - len(malformed) : -len(bad)]
    )
    for i, (frame, row) in enumerate(zip(frames + [estop, transport], rows)):
        text, values = row.split("|")
        values = list(map(int, values.split()))
        assert len(values) == 12
        if i < len(expected):
            active, history, state = expected[i]
            reason = 8 if active or history else 0
            if reason == 0:
                state = 255
        elif i == len(expected):
            active, history, state, reason = 0, 0, 1, 4
        else:
            active, history, state, reason = 4, 4, 10, 16
        assert values == [
            1,
            reason,
            frame[37],
            state,
            active,
            history,
            237,
            0,
            0,
            0,
            0,
            0,
        ], (i, values)
        line = (
            f"DATA state=SAFE mode=VF fw_build={PAIR[0]} bp_fw_build={PAIR[1]} bp_status={frame[3]} bp_fault={frame[9]} bp_age_ms=12 bp_mcsdk_telemetry=1 research_native_valid=1 algorithm_selected=2"
            + " bp_seq=237" + text
        )

        def read(x):
            bridge = web.RpcBridge.__new__(web.RpcBridge)
            bridge._call = lambda *a, **k: [1, 0, None, x]
            ok, data, err = bridge.get()
            assert ok and not err
            return data

        array = [0] * 99
        array[26:29] = [12, frame[3], frame[9]]
        array[30] = 237
        array[70:79] = [PAIR[0], 0, 1, 1, 0, 3, 0, 1, PAIR[1]]
        array[79:91] = values
        for d in [read(line), read(array)]:
            assert (
                d["mc_diag_valid"] == d["bp_diag_valid"] == 1
                and d["mc_fault_live_mask_available"]
            )
            assert (
                d["mc_fault_current_mask"] == active
                and d["bp_fault_occurred_mask"] == history
                and d["mc_fault_reason"] == reason
            )
            desc = d["mc_fault_detail"]
            assert (
                "CRC" not in desc
                and f"0x{active:04X}" in desc
                and f"0x{history:04X}" in desc
            )
            if i == 1:
                assert (
                    "FAULT_OVER" in desc
                    and not d["mc_fault_active_names"]
                    and d["mc_fault_history_names"] == ["MC_UNDER_VOLT"]
                )
            if i == 2:
                assert (
                    d["mc_fault_active_names"] == ["MC_OVER_CURR"]
                    and "MC_DP_FAULT" in desc
                )
            if i == 5:
                assert "UNKNOWN_BITS_0x8000" in desc
        assert read(line)["mc_confirmed_algorithm"] == "FOC"
        if i == 0:
            from local_stop_hmi_selftest import run_api, events
            from air56_release_guard import live_diagnostic_ok

            live = read(line)
            rows_http = run_api(web, [live])
            final, logs_http = rows_http[0]
            assert (
                live_diagnostic_ok(final)
                and "MC_UNDER_VOLT" in final["mc_fault_detail"]
            )
            context = events(logs_http)[-1]
            assert not context["controller_masks_are_first_fault_snapshot"]
            assert context["controller_mask_scope"] == "live_and_occurred"

            class Logs:
                def __init__(self):
                    self.entries = []

                def add(self, msg):
                    self.entries.append(msg)

            logs = Logs()
            app = web.AppState(object(), logs, status_log_interval=60)
            for seq in (237, 238, 239, 255, 0, 1):
                d = read(
                    line.replace("mc_fault_sequence=237", f"mc_fault_sequence={seq}")
                        .replace("bp_seq=237", f"bp_seq={seq}")
                )
                assert d["mc_live_reply_sequence"] == seq
                app.maybe_log_fault_diagnostics(d)
            assert sum("MC_FAULT_DIAG" in row for row in logs.entries) == 1
            app.maybe_log_fault_diagnostics(
                read(line.replace("mc_fault_current_mask=4", "mc_fault_current_mask=0"))
            )
            assert sum("MC_FAULT_DIAG" in row for row in logs.entries) == 2
            if hmi_root is not None:
                for bad_sequence in (
                    line.replace(" bp_seq=237", ""), line.replace("bp_seq=237", "bp_seq=238"),
                    line.replace("=237", "=256"), line.replace("=237", "=237.5"),
                    array[:30] + [238] + array[31:], array[:30] + [237.5] + array[31:],
                ):
                    d = read(bad_sequence)
                    assert not d["mc_diag_valid"] and not d["mc_fault_live_mask_available"]
                    assert d["mc_live_reply_sequence"] is None
            for broken in (
                line.replace("bp_age_ms=12", "bp_age_ms=300"),
                line.replace("mc_fault_current_mask=4", ""),
                line.replace("mc_fault_occurred_mask=4", ""),
                line.replace(f"bp_fw_build={PAIR[1]}", "bp_fw_build=2026121224"),
                line.replace("bp_status=8", "bp_status=0"),
                array[:84],
            ):
                d = read(broken)
                assert (
                    not d["mc_diag_valid"]
                    and not d["mc_fault_live_mask_available"]
                    and d["mc_fault_active_names"] is None
                ), broken
    # Legacy controllers publish retained diagnostics. A supervisor stop alone
    # must not clone their event, but a new active mask must still be logged.
    logs = Logs()
    app = web.AppState(object(), logs, status_log_interval=60)
    sample = read(
        "DATA state=SAFE mode=VF bp_fault=5 mc_diag_valid=1 mc_fault_reason=12 "
        "mc_uart_error_flags=8 mc_fault_current_mask=64 mc_fault_occurred_mask=1088"
    )
    app.maybe_log_fault_diagnostics(sample)
    app.maybe_log_fault_diagnostics(dict(sample, bp_fault=1, mc_fault=1))
    assert sum("MC_FAULT_DIAG" in row for row in logs.entries) == 1
    app.maybe_log_fault_diagnostics(dict(sample, mc_fault_current_mask=4))
    assert sum("MC_FAULT_DIAG" in row for row in logs.entries) == 2
    # Event context records changes independently of first-cause deduplication.
    from local_stop_hmi_selftest import verify as verify_stop

    checks = []

    def check(ok, label):
        assert ok, label
        checks.append(label)

    verify_stop(web, check)
    assert len(checks) >= 33
    verify_stop(load_server_module(ROOT), check)
    prior = json.loads(
        subprocess.check_output(
            [sys.executable, str(ROOT / "tools/fault_diagnostics_selftest.py")]
        )
    )
    assert prior["pass"] and prior["decoder_cases"] >= 67081
    subprocess.run(
        [sys.executable, str(ROOT / "tests/test_air56_release_guard.py")], check=True
    )
    return dict(
        legacy_decoder_cases=prior["decoder_cases"],
        local_stop_checks=len(checks),
        legacy_1501_failure_reproduced=True,
        elf_fault_cases=len(frames),
        rpc_roundtrips=(len(frames) + 2) * 2,
        rejected_frames=len(bad) + len(malformed),
        invalid_hmi_cases=6,
    )


def host_suite(*, expected_mhz=None):
    import verify_air56_scalar_ramp50 as scalar
    import verify_air56_vf_reference as ref
    import verify_air56_regular_adc_slot as regular
    import verify_air56_sd_edges as edges
    import verify_air56_off_dwt_schedule as off

    for module in (scalar, ref, regular, edges, off):
        module.OUT, module.ELF, module.PAIR = OUT, ELF, PAIR
    assert scalar.web_admission()
    print("Checking archive interruption and mandatory page 315", flush=True)
    ed = edges.edge_replay()
    assert len(ed) == 5
    assert regular.check_safety_timeout()
    sched = off.schedule_cases()
    assert sched["cases"] == 64 and sched["iterations"] == 512
    print("Checking interlocks and emulated ramps", flush=True)
    scalar.interlocks()
    short = scalar.ramp(5, 5000, expected_mhz=expected_mhz)
    long = scalar.ramp(50, 22000, ref.archived_peak, expected_mhz=expected_mhz)
    assert short["timer"] and long["timer"] and long["points"][-1]["frequency_Hz"] == 50
    return dict(
        sd_cases=ed,
        scheduled_off_test=sched,
        archive_defers_ack_for_page_315=True,
        first_break_preserved=True,
        software_interlocks_checked=True,
        adc_timeout_checked=True,
        PC_scalar_5=short,
        PC_scalar_50=long,
    )


def fingerprint():
    return {
        f.relative_to(OUT).as_posix(): digest(f)
        for sub in ("UNOQ_MOTOR", "libraries", "web_hmi")
        for f in (OUT / sub).rglob("*")
        if f.is_file() and "__pycache__" not in f.parts
    }


def release_checks():
    old = json.loads((BASE / "verification.json").read_text())
    assert (
        old["passed"]
        and old["protections_unchanged"]
        and old["current_limit_A"] == 1.35
    )
    assert old["DWT_limit"] == 4000 and old["ADC_age_limit_us"] == 2000
    assert all(
        digest(OUT / "image" / k) == v
        for k, v in old["images_sha256"].items()
        if k != UNO
    )
    assert digest(OUT / "UNOQ_MOTOR" / HEADER) == digest(ROOT / "tools" / HEADER)
    assert digest(OUT / "image" / UNO) != old["images_sha256"][UNO]
    build = OUT / "build/uno"
    manifest = json.loads(
        (build / "unoq_mcsdk_scalar.build-manifest.json").read_text(
            encoding="utf-8-sig"
        )
    )
    assert (
        manifest["firmware_build_id"] == PAIR[0] and manifest["rpc_schema_version"] == 3
    )
    assert "921600" in manifest["transport"]
    for entry in manifest["artifacts"]:
        assert digest(build / entry["file"]) == entry["sha256"].lower()
    assert digest(build / manifest["flash_artifact"]) == digest(OUT / "image" / UNO)
    assert json.loads((build / "llext-check.json").read_text())["pass"]
    assert json.loads((OUT / "prebuild.json").read_text())["inputs"] == fingerprint()
    return dict(
        images_sha256={k: digest(OUT / "image" / k) for k in old["images_sha256"]},
        web_hmi_sha256=digest(OUT / WEB),
        hardware_commands=0,
        hardware_tests=False,
        DWT_limit=4000,
        ADC_age_limit_us=2000,
        current_limit_A=1.35,
        protections_unchanged=True,
        unchanged_native=True,
        pair=list(PAIR),
        inputs=fingerprint(),
    )


def preserve():
    saved = json.loads((BASE / "preserved_inputs_sha256.json").read_text())
    for sub in BASE.iterdir():
        if sub.is_dir() and sub.name.startswith(
            (
                "hardware_install",
                "autonomous_precheck",
                "passive_",
                "control_",
                "idle_verification",
            )
        ):
            for f in sub.rglob("*"):
                if f.is_file():
                    saved.setdefault(f.relative_to(ROOT).as_posix(), digest(f))
    for k, v in saved.items():
        assert digest(ROOT / k) == v, k
    (OUT / "preserved_inputs_sha256.json").write_text(json.dumps(saved, indent=2))
    return len(saved)


def gate():
    if not __debug__:
        raise RuntimeError("Assertions required")
    assert sys.argv[1:] in ([], ["--prebuild"], ["--recheck"])
    results = tests()
    print(results, flush=True)
    if sys.argv[1:] == ["--recheck"]:
        from air56_release_guard import check_report

        sealed = json.loads((OUT / "verification.json").read_text())
        check_report(sealed, PAIR, OUT)
        assert sealed["packet_tests"] == results
        assert all(sealed[k] == v for k, v in release_checks().items())
        assert all(sealed[k] == v for k, v in host_suite().items())
        for name, value in json.loads(
            (OUT / "preserved_inputs_sha256.json").read_text()
        ).items():
            assert digest(ROOT / name) == value, name
        print("Verified sealed build", PAIR)
        return
    if sys.argv[1:]:
        (OUT / "prebuild.json").write_text(
            json.dumps(dict(inputs=fingerprint(), packet_tests=results), indent=2)
        )
        return
    assert not (OUT / "verification.json").exists(), "Already sealed"
    report = release_checks()
    report.update(host_suite())
    report.update(preserved_files=preserve(), packet_tests=results, passed=True)
    from air56_release_guard import check_report

    check_report(report, PAIR, OUT)
    assert report["inputs"] == fingerprint()
    with (OUT / "verification.json").open("x") as out:
        json.dump(report, out, indent=2)
    print("Sealed", PAIR, report["preserved_files"], flush=True)


if __name__ == "__main__":
    gate()
