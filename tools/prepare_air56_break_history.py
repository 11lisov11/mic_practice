"""Build the separate 1507/1508 Break history candidate on the PC."""
import json
import shutil
import subprocess

from air56_break_adc_timeline import BREAK_HISTORY_PAIR
from prepare_air56_timing_pair import OUT as BASE, PAIR as BASE_PAIR, ROOT, ELF, builder
from prepare_air56_scalar_ramp50 import digest
from prepare_air56_vf_shadow import once

OUT = ROOT / "artifacts/air56_break_history_pc"


def replace_builds(text, old_pair=BASE_PAIR, new_pair=BREAK_HISTORY_PAIR):
    def replace(value):
        return value.replace(str(old_pair[0]), str(new_pair[0])).replace(
            str(old_pair[1]), str(new_pair[1]))
    if "def _vbus_calibration_identity_matches(" in text:
        start = text.index("def _vbus_calibration_identity_matches(")
        end = text.index("    contract = {", start)
        return replace(text[:start]) + text[start:end] + replace(text[end:])
    return replace(text)


def copy_sources(base, target):
    target.mkdir()
    for folder in ("Src", "Inc", "Drivers", "MCSDK_v6.4.2-Full", "STM32CubeIDE",
                   "UNOQ_MOTOR", "libraries", "web_hmi"):
        shutil.copytree(base / folder, target / folder, ignore=shutil.ignore_patterns(
            "Debug", "Release", "__pycache__"))
    shutil.copyfile(base / "AIR56B2_profile.json", target / "AIR56B2_profile.json")
    for rule in (base / "STM32CubeIDE/Debug").rglob("*"):
        if rule.is_file() and (rule.suffix == ".mk" or rule.name in ("makefile", "objects.list")):
            dest = target / rule.relative_to(base)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(rule.read_text().replace(str(base), str(target)).replace(base.as_posix(), target.as_posix()))


def version_peers(target, old_pair, new_pair):
    for path in (target / "UNOQ_MOTOR").glob("*"):
        if path.suffix in (".h", ".ino", ".cpp"):
            path.write_text(replace_builds(path.read_text(encoding="utf-8"), old_pair, new_pair), encoding="utf-8")
    for filename in ("server.py", "static/app.js", "static/index.html"):
        path = target / "web_hmi" / filename
        path.write_text(replace_builds(path.read_text(encoding="utf-8"), old_pair, new_pair), encoding="utf-8")


def stage():
    proof = json.loads((BASE / "pc_verification.json").read_bytes())
    service = json.loads((ROOT / "artifacts/air56_calibration_service/service_verification.json").read_bytes())
    assert proof["pair"] == list(BASE_PAIR) and proof["passed"]
    assert digest(ELF) == proof["images_sha256"][ELF.name] == service["images_sha256"][ELF.name]
    copy_sources(BASE, OUT)

    wire = OUT / "Inc/air56_lso_uno.inc"
    wire.write_text(once(replace_builds(wire.read_text(encoding="utf-8")),
        "    if (air56_trip_saved && number >= AIR56_HISTORY_FIRST_PAGE &&",
        """    const bool captured_break = air56_timeline_event_page.magic == AIR56_TIMELINE_EVENT_MAGIC &&
        air56_timeline_event_page.epoch == air56_lso_trace.start_ms &&
        (air56_timeline_event_page.flags & AIR56_TL_BREAK);
    if ((air56_trip_saved || captured_break) && number >= AIR56_HISTORY_FIRST_PAGE &&"""),
        encoding="utf-8")
    tasks = OUT / "Src/mc_tasks.c"
    text = tasks.read_text(encoding="utf-8")
    text = once(text, "if (!air56_trip_saved) { AIR56_RecordHistory(measured, PWM_Handle_M1._Super.Sector, true); }",
        """if (!air56_trip_saved && LL_TIM_IsEnabledAllOutputs(TIM1)) {
        AIR56_RecordHistory(measured, PWM_Handle_M1._Super.Sector, true);
      }""")
    text = once(text, "    AIR56_RecordHistory(measured, PWM_Handle_M1._Super.Sector, false);",
        """    /* Break has already removed MOE, even if its IRQ is pending. */
    if (LL_TIM_IsEnabledAllOutputs(TIM1)) {
      AIR56_RecordHistory(measured, PWM_Handle_M1._Super.Sector, false);
    }""")
    tasks.write_text(text, encoding="utf-8")
    version_peers(OUT, BASE_PAIR, BREAK_HISTORY_PAIR)


def build_images(target):
    builder.OUT = target
    builder.build()
    with (target / "build_uno.log").open("w") as log:
        subprocess.run(["pwsh", "-NoProfile", "-File", ROOT / "tools/build_unoq_mcsdk_scalar.ps1",
                        "-Sketch", target / "UNOQ_MOTOR", "-OutputDirectory", target / "build/uno",
                        "-LibrariesDirectory", target / "libraries"], check=True, stdout=log,
                       stderr=subprocess.STDOUT)


def build():
    assert __debug__
    stage()
    build_images(OUT)
    print("Built offline", BREAK_HISTORY_PAIR)


if __name__ == "__main__":
    build()
