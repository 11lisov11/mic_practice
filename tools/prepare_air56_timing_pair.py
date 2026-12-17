"""Build a separate PC candidate. Never upload, arm, reset or contact a device."""
import json
import shutil
import subprocess
from pathlib import Path

import prepare_air56_start_pulses as builder
import verify_air56_probe_freeze as diag
from air56_break_adc_timeline import TIMING_PAIR as PAIR
from air56_release_guard import check_report
from prepare_air56_live_faults import OUT as RELEASE, UNO, HEADER, SKETCH
from prepare_air56_operator_hmi import OUT as UI, prepare
from prepare_air56_regular_adc_slot import stage_release, RCM
from prepare_air56_scalar_ramp50 import ROOT, TASKS, digest
from prepare_air56_sd_edges import OUT as BASE, PAIR as BASE_PAIR
from prepare_air56_vf_shadow import once
from verify_air56_regular_wait import precheck

OUT = ROOT/"artifacts/air56_timing_pair"
ELF = OUT/"image/ACIM-AIR56B2-LSO_FOC.elf"
HISTORY = "Inc/air56_trip_history.inc"
WIRE = "Inc/air56_lso_uno.inc"


def versioned(text):
    if "def _vbus_calibration_identity_matches(" in text:
        # Preserve the exact allowlist. A build number replacement cannot
        # establish calibration equivalence or authorize a new combination.
        start = text.index("def _vbus_calibration_identity_matches(")
        end = text.index("    contract = {", start)
        return versioned(text[:start]) + text[start:end] + versioned(text[end:])
    return (text.replace("2026121503", str(PAIR[0])).replace("2026121502", str(PAIR[1]))
            .replace("Uno 1503 и Nucleo 1502", "Uno 1505 и Nucleo 1506"))


def manager(source):
    source = once(precheck(source), "static bool AIR56_TryStartRegular(",
                  "volatile uint32_t air56_regular_waiting;\n\nstatic bool AIR56_TryStartRegular(")
    return once(source, "  if (!AIR56_TryStartRegular(regConv->regADC))",
                """  /* Lower priority than the ADC IRQ. Observe only, including timeout. */
  air56_regular_waiting = 1U;
  const bool launched = AIR56_TryStartRegular(regConv->regADC);
  air56_regular_waiting = 0U;
  if (!launched)""")


def tagged(source):
    return once(source, "  r->reserved = 0;", """  /* History write time, not the ADC aperture. No peripheral writes.
   * Bit 15 marks the format. Bit 14 records an interrupted regular wait.
   * SysTick down-counter, in units of eight CPU ticks (reload 84999). */
  extern volatile uint32_t air56_regular_waiting;
  const uint32_t remaining = SysTick->VAL;
  r->reserved = (uint16_t)(0x8000U | (air56_regular_waiting ? 0x4000U : 0U) |
                          (remaining <= 84999U ? remaining >> 3 : 0x3fffU));""")


def sources():
    for sub in ("Src", "Inc", "Drivers", "MCSDK_v6.4.2-Full", "UNOQ_MOTOR", "libraries","web_hmi"):
        for path in sorted((OUT/sub).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                yield path
    yield OUT/"AIR56B2_profile.json"


def fingerprint():
    return {f.relative_to(OUT).as_posix():digest(f) for f in sources()}


def stage():
    from tempfile import TemporaryDirectory
    release = json.loads((RELEASE/"verification.json").read_bytes())
    check_report(release, (2026121503, 2026121502), RELEASE)
    assert digest(BASE/"image"/ELF.name) == release["images_sha256"][ELF.name]
    with TemporaryDirectory() as work:
        assert prepare(Path(work)) == json.loads((UI/"pc_verification.json").read_bytes())["inputs_sha256"]
        for key, sha in json.loads((UI/"pc_verification.json").read_bytes())["inputs_sha256"].items():
            assert digest(UI/key) == sha
    stage_release(BASE, OUT, BASE_PAIR)
    for name, edit in ((TASKS, diag.monitored_tasks), (diag.IRQ, diag.separate_driver_fault),
                       (RCM, manager), (HISTORY, tagged), (WIRE, versioned)):
        text = (BASE/name).read_text(encoding="utf-8")
        updated = edit(text)
        assert updated != text
        (OUT/name).write_text(updated, encoding="utf-8")
    shutil.copyfile(ROOT/"tools/air56_idle_watch.inc", OUT/"Inc/air56_idle_watch.inc")
    for sub in ("UNOQ_MOTOR", "libraries"):
        shutil.copytree(RELEASE/sub, OUT/sub, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    for path in (OUT/SKETCH, OUT/"UNOQ_MOTOR"/HEADER):
        path.write_text(versioned(path.read_text(encoding="utf-8")),encoding="utf-8")
    for sub in ("server.py", "static/app.js", "static/index.html", "static/style.css"):
        path = OUT/"web_hmi"/sub
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(versioned((UI/"web_hmi"/sub).read_bytes().decode()).encode())
    (OUT/"prebuild.json").write_text(json.dumps(dict(pair=PAIR, inputs=fingerprint()), indent=2))


def build():
    if not __debug__ or OUT.exists():
        raise RuntimeError("Enable assertions and use a fresh candidate directory")
    stage()
    builder.OUT = OUT
    builder.build()
    with (OUT/"build_uno.log").open("w") as log:
        subprocess.run(["pwsh","-NoProfile","-File",ROOT/"tools/build_unoq_mcsdk_scalar.ps1",
                        "-Sketch",OUT/"UNOQ_MOTOR","-OutputDirectory",OUT/"build/uno",
                        "-LibrariesDirectory",OUT/"libraries"],check=True,stdout=log,stderr=subprocess.STDOUT)
    shutil.copyfile(OUT/"build/uno/UNOQ_MOTOR.ino.elf-zsk.bin",OUT/"image"/UNO)
    assert json.loads((OUT/"prebuild.json").read_bytes())["inputs"] == fingerprint()
    print("PC build complete", PAIR)


if __name__ == "__main__":
    build()
