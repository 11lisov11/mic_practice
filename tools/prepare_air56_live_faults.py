"""Build only Uno Q. Keep the 1502 Nucleo image byte-for-byte unchanged."""

import json
import shutil
import subprocess
import sys
from prepare_air56_sd_edges import OUT as BASE
from prepare_air56_scalar_ramp50 import ROOT, digest
from prepare_air56_vf_shadow import once
from air56_break_adc_timeline import LIVE_FAULT_PAIR as PAIR

OUT = BASE.with_name("air56_live_faults_release")
UNO = "UNOQ-LSO_CAPTURE.elf-zsk.bin"
HEADER = "air56_live_faults.h"
SKETCH = "UNOQ_MOTOR/UNOQ_MOTOR.ino"
WEB = "web_hmi/server.py"


def stage():
    if PAIR != (2026121503, 2026121502):
        raise ValueError("Update the protocol fixtures for this release")
    approved = json.loads((BASE / "verification.json").read_text())
    if (
        not approved["passed"]
        or approved["pair"] != [2026121501, 2026121502]
        or digest(BASE / WEB) != approved["web_hmi_sha256"]
    ):
        raise RuntimeError("unverified base")
    OUT.mkdir(exist_ok=True)
    (OUT / "image").mkdir(exist_ok=True)
    for name, value in approved["images_sha256"].items():
        if digest(BASE / "image" / name) != value:
            raise RuntimeError(name)
        if name != UNO:
            shutil.copyfile(BASE / "image" / name, OUT / "image" / name)
    for folder in ("UNOQ_MOTOR", "libraries", "web_hmi"):
        shutil.copytree(
            BASE / folder,
            OUT / folder,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    shutil.copyfile(ROOT / "tools" / HEADER, OUT / "UNOQ_MOTOR" / HEADER)
    data = (BASE / SKETCH).read_text(encoding="utf8")
    data = once(data, "FW_BUILD_ID = 2026121501U", "FW_BUILD_ID = 2026121503U")
    data = once(
        data, '#include "nucleo_fault_diagnostics.h"', '#include "air56_live_faults.h"'
    )
    data = once(
        data,
        "g_mc_diagnostics = decode_nucleo_fault_diagnostics(rx,",
        "g_mc_diagnostics = decode_air56_live_faults(rx,",
    )
    (OUT / SKETCH).write_text(data, encoding="utf8")
    from air56_fault_panel import update

    (OUT / WEB).write_text(
        update((BASE / WEB).read_text(encoding="utf8")), encoding="utf8"
    )


def build():
    if not __debug__:
        raise RuntimeError("release tests require assertions")
    if (OUT / "verification.json").exists():
        raise RuntimeError("Release already sealed. Use a new directory.")
    stage()
    subprocess.run(
        [sys.executable, str(ROOT / "tools/verify_air56_live_faults.py"), "--prebuild"],
        check=True,
    )
    with (OUT / "build_uno.log").open("w") as log:
        subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-File",
                str(ROOT / "tools/build_unoq_mcsdk_scalar.ps1"),
                "-Sketch",
                str(OUT / "UNOQ_MOTOR"),
                "-OutputDirectory",
                str(OUT / "build/uno"),
                "-LibrariesDirectory",
                str(OUT / "libraries"),
            ],
            check=True,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    shutil.copyfile(OUT / "build/uno/UNOQ_MOTOR.ino.elf-zsk.bin", OUT / "image" / UNO)
    subprocess.run(
        [sys.executable, str(ROOT / "tools/verify_air56_live_faults.py")], check=True
    )


if __name__ == "__main__":
    build()
