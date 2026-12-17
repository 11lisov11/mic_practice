"""Stage the current pre-trigger recorder in a new offline build directory."""
import shutil
from pathlib import Path

import prepare_air56_start_pulses as builder
from prepare_air56_vf_shadow import once
from verify_air56_lease_stack import STAGE as BASE

OUT = BASE.with_name("air56_trip_history")
PAIR = (2026120105, 2026120106)


def prepare():
    for folder in ("Src", "Inc", "Drivers", "MCSDK_v6.4.2-Full", "STM32CubeIDE",
                   "UNOQ_MOTOR", "libraries", "web_hmi"):
        shutil.copytree(BASE / folder, OUT / folder, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("Debug", "__pycache__", "Release"))
    shutil.copyfile(BASE / "AIR56B2_profile.json", OUT / "AIR56B2_profile.json")
    for f in (BASE / "STM32CubeIDE/Debug").rglob("*"):
        if f.is_file() and (f.suffix == ".mk" or f.name in ("makefile", "objects.list")):
            target = OUT / f.relative_to(BASE)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f.read_text().replace(str(BASE), str(OUT)).replace(BASE.as_posix(), OUT.as_posix()))

    shutil.copyfile(Path(__file__).with_name("air56_trip_history.inc"), OUT / "Inc/air56_trip_history.inc")
    tasks = OUT / "Src/mc_tasks.c"
    s = tasks.read_text(encoding="utf8")
    s = once(s, "static volatile bool air56_trip_saved;", 'static volatile bool air56_trip_saved;\n#include "air56_trip_history.inc"')
    s = once(s, "  air56_lso_trace.rows = air56_lso_trace.count", "  air56_history.written = 0;\n  air56_lso_trace.rows = air56_lso_trace.count")
    s = once(s, "  air56_trip_record[0] =", "  AIR56_RecordHistory(*measured, pwm->_Super.Sector, pwm->_Super.TurnOnLowSidesAction);\n  air56_trip_record[0] =")
    s = once(s, "      AIR56_RecordAxis(&air56_axis[3]", "      if (!air56_trip_saved) { AIR56_RecordHistory(measured, PWM_Handle_M1._Super.Sector, true); }\n      AIR56_RecordAxis(&air56_axis[3]")
    key = "  if (Mci[M1].State == START && air56_algorithm == AIR56_MODE_VF)"
    s = once(s, key, "  if (air56_lso_trace.active && !air56_trip_saved) { AIR56_RecordHistory(measured, PWM_Handle_M1._Super.Sector, false); }\n" + key)
    key = "    if (air56_lso_overcurrent(measured.a, measured.b)) { code |= MC_OVER_CURR; }"
    assert s.count(key) == 3
    tasks.write_text(s.replace(key, key + "\n    AIR56_RecordHistory(measured, sector, false);"), encoding="utf8")

    for name in ("Inc/air56_lso_uno.inc", "UNOQ_MOTOR/UNOQ_MOTOR.ino", "web_hmi/server.py"):
        p = OUT / name
        s = p.read_text(encoding="utf8").replace("2026120103", str(PAIR[0])).replace("2026120104", str(PAIR[1]))
        if name.endswith(".inc"):
            s = once(s, "PAGE_NONE, PAGE_CURRENT", "PAGE_NONE, PAGE_HISTORY, PAGE_CURRENT")
            key = "    if (number == 292U"
            s = once(s, key, "    if (air56_trip_saved && number >= AIR56_HISTORY_FIRST_PAGE &&\n"
                     "        number - AIR56_HISTORY_FIRST_PAGE < AIR56_HistoryCount()) return PAGE_HISTORY;\n" + key)
            s = once(s, "i <= 292U;", "i <= AIR56_HISTORY_LAST_PAGE;")
            s = once(s, "i < 36;", "i <= AIR56_HISTORY_LAST_PAGE - 257U;")
            s = once(s, "page_index <= 292U", "page_index <= AIR56_HISTORY_LAST_PAGE")
            key = "        else if (kind == PAGE_LEASE)"
            s = once(s, key, """        else if (kind == PAGE_HISTORY) {
            unsigned oldest = air56_history.written - AIR56_HistoryCount();
            unsigned index = (oldest + air56_page - AIR56_HISTORY_FIRST_PAGE) % AIR56_HISTORY_LENGTH;
            memcpy(p + 7, &air56_history.samples[index], sizeof(air56_history_sample));
        }
""" + key)
        elif name.endswith(".ino"):
            s = once(once(s, "g_ma_value <= 292U", "g_ma_value <= 308U"), "page>292U", "page>308U")
        else:
            s = once(s, "int(page[2]) <= 292", "int(page[2]) <= 308")
        p.write_text(s, encoding="utf8")

    builder.OUT = OUT
    builder.build()


if __name__ == "__main__":
    prepare()
