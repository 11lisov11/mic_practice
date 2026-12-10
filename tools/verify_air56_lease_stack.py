"""Replay the captured lease failure and measure an explicitly nested ADC interrupt on the PC."""
import json
import math
import re
import struct
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm_const as arm

import verify_air56_capture_ack as archive
import verify_air56_lso_adc_window as adc
from read_air56_lso_capture import decode, download_pages
from verify_air56_adc_zero import polarize
from verify_air56_lso_timing_aspep import DWT, Firmware, TIM1
from verify_air56_lso_uno_capture import UnoExchange

BASE = archive.STAGE
STAGE = BASE.with_name("air56_lease_stack")
PAIR = (2026120103, 2026120104)
RUN = BASE / "vf_5hz_20261201_154149_297536"


def compiler_frames(stage):
    sizes = {}
    for path in (stage / "STM32CubeIDE/Debug").rglob("*.su"):
        for line in path.read_text(errors="replace").splitlines():
            match = re.search(r":([\w.]+)\s+(\d+)\s+static", line)
            if match:
                sizes[match[1]] = int(match[2])
    return sizes


def nested(stage, pair):
    sizes = compiler_frames(stage)
    # SysTick tail-calls MC_RunMotorControlTasks. Do not count the SysTick
    # software frame after its tail call. Reserve both M4F extended IRQ frames.
    frames = {name: sizes[name] for name in ("main", "AIR56_OffDwtService",
              "MC_RunMotorControlTasks", "MC_Scheduler", "TSK_MediumFrequencyTaskM1")}
    reserved = sum(frames.values()) + 2 * 104
    result = {}

    class Observed(Exception):
        pass

    def setup(fw, pwm):
        zero = polarize(fw, pwm)
        original_call = fw.call

        def inject(name, *args):
            if name != "ADC1_2_IRQHandler":
                return original_call(name, *args)
            top = fw.sym["_estack"]
            low = [top]
            tick_stores = []
            def measure(cpu, addr, size, data):
                low[0] = min(low[0], cpu.reg_read(arm.UC_ARM_REG_SP))
            def write(cpu, access, addr, size, value, data):
                if addr <= fw.sym["uwTick"] < addr + size:
                    tick_stores.append(dict(pc=hex(cpu.reg_read(arm.UC_ARM_REG_PC)),
                                            value=value, r1=cpu.reg_read(arm.UC_ARM_REG_R1)))
            fw.cpu.hook_add(UC_HOOK_CODE, measure)
            fw.cpu.hook_add(UC_HOOK_MEM_WRITE, write)
            # The normal fixture restarts each call at _estack. Keep the actual
            # IRQ machine code and peripherals, changing only its entry SP.
            fw.sym["_estack"] = top - reserved
            try:
                original_call(name, *args)
            finally:
                fw.sym["_estack"] = top
            result.update(frames=frames, exception_bytes=208, lowest_sp=hex(low[0]),
                          bss_end=hex(fw.sym["_ebss"]), margin=low[0] - fw.sym["_ebss"],
                          tick_address=hex(fw.sym["uwTick"]), tick_stores=tick_stores)
            raise Observed
        fw.call = inject
        return zero

    adc.startup.NEW = pair
    try:
        adc.model_from_timer(stage / "image" / archive.ELF.name, stage, 320, duration_ms=2,
            prepare_feedback=setup, algorithm=1, caps=3, expect_run=False, use_adc_irq=True)
    except Observed:
        return result
    raise AssertionError("ADC interrupt not exercised")


def test_clocks(elf, captured, jump):
    link = UnoExchange(elf, PAIR[1], caps=3)
    link.qualify_link_and_bus()
    assert link.start()
    link.emulate_running()
    if jump:
        # Replay the measured discontinuity while keeping peripheral time at 1 ms.
        link.fw.put(link.s["uwTick"], captured["end_ms"])
        link.fw.put(DWT, (link.now + 1) * 170000)
        link.fw.call("MC_Scheduler")
    else:
        for _ in range(299):
            link.poll()
        assert link.fw.get(TIM1 + 0x44) & 0x8000
        link.poll()
    assert link.fw.get(link.trace + 20) == 3 and not link.fw.get(TIM1 + 0x44) & 0x8000
    # Only the clock test above models a HAL jump. The following archive
    # handshake uses a progressing mock clock with regular, fresh OFF frames.
    def rpc(path, body=None):
        if body:
            _, opcode, value = body["cmd"].split()
            archive.cfg(link, 7 if opcode == "PAGE" else 8, int(value, 10 if opcode == "PAGE" else 16))
            return
        frames = link.send()
        return dict(fw_build=PAIR[0], mc_fw_build=PAIR[1], state="SAFE", pwm=0,
                    bp_status=frames[0][3], mc_age_ms=0, mc_lso_page_hex=frames[2].hex())
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        download_pages(rpc, folder)
        event = json.loads((folder / "lease.json").read_text())
    assert event["gap_dwt_ms_modulo_wrap"] == (1 if jump else 300)
    assert event["gap_hal_ms"] > 300 if jump else event["gap_hal_ms"] == 300
    return event


if __name__ == "__main__":
    old = nested(BASE, archive.PAIR)
    new = nested(STAGE, PAIR)
    print(old, new, flush=True)
    assert old["margin"] < 0 and new["margin"] > 0 and not new["tick_stores"]
    old_symbols = Firmware(archive.ELF).sym
    store = old["tick_stores"][0]
    assert int(store["pc"], 16) == (old_symbols["ACIM_LSO_CalcAngleVoltage"] & ~1) + 24
    assert store["value"] == store["r1"]
    elf = STAGE / "image" / archive.ELF.name
    captured, rows = decode((RUN / "capture/capture.bin").read_bytes())
    assert captured["stop_reason"] == 3 and captured["injected_samples"] == 9385
    # Interpret the corrupted timestamp as the same packed q/d argument that
    # the compiled store writes. This is a consistency check, not a sensor.
    q, d = struct.unpack("<hh", struct.pack("<I", captured["end_ms"]))
    bus = json.loads((RUN / "before_start.json").read_text())["bp_vdc"]
    voltage = math.hypot(q, d) * bus / (32767 * math.sqrt(3))
    implied_hz = voltage / 15 * 5
    carrier_s = captured["injected_samples"] / 16000
    assert abs(implied_hz - carrier_s * 5) < .04
    true_timeout = test_clocks(elf, captured, False)
    corrupted_time = test_clocks(elf, captured, True)
    steps, lso = Firmware(elf).off_dwt_fixture()
    assert len(steps) == len(lso) == 64 and max(steps) <= 4000
    archive.ELF, archive.PAIR = elf, PAIR
    archive.test_busy(False)
    archive.test_busy(True)
    with tempfile.TemporaryDirectory() as temp:
        receipt = archive.test_archive(Path(temp))
    result = dict(pair=PAIR, old_nested=old, new_nested=new, captured=captured,
                  last_adc_ms=rows[-1][0]/170000, true_timeout=true_timeout,
                  injected_hal_error=corrupted_time, archive=receipt, cases=len(steps),
                  observed_word_as_qd=dict(q=q, d=d, bus_V=bus, equivalent_peak_V=voltage,
                      implied_vf_hz=implied_hz, carrier_duration_s=carrier_s),
                  emulated_max_instructions=max(steps), physical_DWT_measured=False)
    (STAGE / "verification.json").write_text(json.dumps(result, indent=2))
