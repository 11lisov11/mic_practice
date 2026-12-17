"""Stage the paired V/f S-curve candidate without contacting either board."""
import json
import shutil

from air56_break_adc_timeline import SMOOTH_VF_PAIR as PAIR
from prepare_air56_break_history import build_images, copy_sources, replace_builds, version_peers
from prepare_air56_start_guard import (OUT as BASE, PAIR as OLD, ROOT, UNO, WIRE,
                                       digest, fingerprint, once)

OUT = BASE.with_name("air56_vf_scurve_pc")
ELF = OUT / "image/ACIM-AIR56B2-LSO_FOC.elf"
HEADER = "air56_vf_scurve.h"


def tasks(source):
    source = once(source, "static uint16_t air56_vf_millihz;",
                  '#include "air56_vf_scurve.h"\nstatic uint16_t air56_vf_ticks;\nstatic uint16_t air56_vf_millihz;')
    source = once(source, """  const uint16_t target = air56_long_scalar ? 50000U : 5000U;
  const uint16_t step = air56_long_scalar ? 5U : 10U;
  if (air56_vf_millihz < target) { air56_vf_millihz += step; }""",
                  "  air56_vf_millihz = AIR56_VfNext(&air56_vf_ticks, air56_long_scalar);")
    return once(source, "              air56_vf_millihz = 0;",
                "              air56_vf_ticks = 0;\n              air56_vf_millihz = 0;")


def stage(target):
    proof = json.loads((BASE/"pc_verification.json").read_bytes())
    assert proof["passed"] and proof["pair"] == list(OLD)
    assert fingerprint(BASE) == json.loads((BASE/"prebuild.json").read_bytes())
    assert digest(BASE/"image"/ELF.with_suffix(".bin").name) == proof["metadata"]["images"][ELF.with_suffix(".bin").name]
    copy_sources(BASE, target)
    shutil.copyfile(ROOT/"tools"/HEADER, target/"Inc"/HEADER)
    src = target/"Src/mc_tasks.c"
    src.write_text(tasks(src.read_text(encoding="utf-8")), encoding="utf-8")
    wire = target/WIRE
    wire.write_text(replace_builds(wire.read_text(encoding="utf-8"), OLD, PAIR), encoding="utf-8")
    version_peers(target, OLD, PAIR)
    panel = target/"web_hmi/server.py"
    text = panel.read_text(encoding="utf-8")
    for old, new in (("Uno 1511 и Nucleo 1512", "Uno 1601 и Nucleo 1602"),
                     ("For the 1511/1512", "For the 1601/1602"),
                     (".1511-1512.json", ".1601-1602.json"),
                     ("V/f без нагрузки: 5 Гц на 5 с или плавно до 50 Гц с автостопом на 22 с.",
                      "V/f без нагрузки. Разгон до 5 Гц за 3 с или до 50 Гц за 21 с. Автостоп через 5 или 22 с.")):
        text = once(text, old, new)
    panel.write_text(text, encoding="utf-8")
    (target/"prebuild.json").write_text(json.dumps(fingerprint(target), indent=2))


def build():
    if not __debug__ or OUT.exists():
        raise RuntimeError("Enable assertions and use a new output directory")
    stage(OUT)
    build_images(OUT)
    shutil.copyfile(OUT/"build/uno/UNOQ_MOTOR.ino.elf-zsk.bin", OUT/"image"/UNO)
    assert fingerprint(OUT) == json.loads((OUT/"prebuild.json").read_bytes())
    print("Offline build", PAIR, OUT)


if __name__ == "__main__":
    build()
