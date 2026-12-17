"""Compare every emulated TIM1 compare write in the baseline and diagnostic images."""

import json
import math
import shutil
import struct
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256

from unicorn import UC_HOOK_MEM_WRITE
import verify_air56_lso_adc_window as adc
from prepare_air56_vf_shadow import BASE, NEW, OUT
from verify_air56_adc_zero import polarize
from verify_air56_lso_step_window import page
from verify_air56_lso_timing_aspep import Firmware, TIM1

NAME = "ACIM-AIR56B2-LSO_FOC.elf"
ROW = struct.Struct("<IIhhhh hH fff")


def run(case):
    baseline = case == "prior"
    stage = BASE if baseline else OUT
    adc.startup.NEW = (2026112345, 2026112346) if baseline else NEW
    registers = sha256()
    written = 0
    snapshots = []

    def setup(fw, pwm):
        def record(cpu, access, address, size, value, data):
            nonlocal written
            registers.update(struct.pack("<IBI", address, size, value))
            written += 1

        fw.cpu.hook_add(UC_HOOK_MEM_WRITE, record, begin=TIM1 + 0x34, end=TIM1 + 0x43)
        return polarize(fw, pwm)

    def read(link):
        if case != "candidate":
            return
        epoch = link.fw.get(link.trace + 12)
        for n in range(16):
            sample = ROW.unpack(page(link, 274 + n, epoch))
            assert sample[:2] == (epoch, 17600 + (n // 8) * 32000 + (n % 8) * 400)
            assert sample[7] in (319, 320, 321)
            assert all(math.isfinite(x) for x in sample[-3:])
            snapshots.append(sample)
        assert max(abs(r[-2]) for r in snapshots) > 20
        assert any(r[4] or r[5] for r in snapshots)
        assert any(r[2] or r[3] for r in snapshots)

    trip = case == "overcurrent"
    result = adc.model_from_timer(
        stage / "image" / NAME,
        stage,
        320.0,
        duration_ms=100 if trip else 5000,
        prepare_feedback=setup,
        algorithm=1,
        caps=3,
        expect_run=False,
        use_adc_irq=True,
        expected_fault=0x40 if trip else 0,
        output=read,
        sample_currents=(
            lambda tick: (1.5, -0.75, -0.75) if tick >= 640 else (0.0, 0.0, 0.0)
        )
        if trip
        else None,
    )
    return dict(
        ccr_sha256=registers.hexdigest(),
        writes=written,
        model=result,
        records=snapshots,
    )


if __name__ == "__main__":
    with ProcessPoolExecutor(max_workers=3) as pool:
        jobs = {k: pool.submit(run, k) for k in ("prior", "candidate", "overcurrent")}
        results = {k: v.result() for k, v in jobs.items()}
    assert results["prior"]["ccr_sha256"] == results["candidate"]["ccr_sha256"]
    assert results["candidate"]["writes"] >= 4 * 79000
    assert results["overcurrent"]["model"]["stop_ms"] == 40
    fw = Firmware(OUT / "image" / NAME)
    timing, _ = fw.off_dwt_fixture()
    assert len(timing) == 64 and max(timing) < 4000
    uno = OUT / "build/uno"
    manifest = json.loads((uno / "unoq_mcsdk_scalar.build-manifest.json").read_text())
    assert manifest["firmware_build_id"] == NEW[0]
    target = OUT / "image/UNOQ-LSO_CAPTURE.elf-zsk.bin"
    shutil.copyfile(uno / manifest["flash_artifact"], target)
    assert sha256(target.read_bytes()).hexdigest() == next(
        x["sha256"].lower()
        for x in manifest["artifacts"]
        if x["file"] == manifest["flash_artifact"]
    )
    report = dict(
        builds=NEW,
        cases=results,
        off_emulator_max_instructions=max(timing),
        off_emulator_cases=len(timing),
        physical_DWT_measured=False,
        board_commands=0,
        ram_after_bss=fw.sym["_estack"] - fw.sym["_ebss"],
    )
    (OUT / "verification.json").write_text(json.dumps(report, indent=2))
    print(
        results["candidate"]["writes"],
        len(results["candidate"]["records"]),
        max(timing),
    )
