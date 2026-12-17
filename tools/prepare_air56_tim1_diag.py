"""Build a separate offline pair for short V/f TIM1 diagnostics."""

import json
import shutil
from pathlib import Path

from prepare_air56_break_history import (
    build_images,
    copy_sources,
    replace_builds,
    version_peers,
)
from prepare_air56_cold_dwt import ELF as PRIOR
from prepare_air56_cold_dwt import OUT as BASE
from prepare_air56_cold_dwt import PAIR as OLD
from prepare_air56_cold_dwt import UNO, WIRE, digest, fingerprint, once

PAIR = (2026121605, 2026121606)
OUT = BASE.with_name("air56_tim1_diag_pc")
ELF = OUT / "image" / PRIOR.name
INC = "Inc/air56_tim1_snapshot.inc"


def transform_tasks(text):
    text = once(
        text,
        "static TIM_TypeDef air56_test_tim;",
        "/* OFF timer fixture is declared with the mutually exclusive V/f recorder. */",
    )
    text = once(
        text,
        "static void air56_capture_begin(uint32_t now)\n{",
        '#include "air56_tim1_snapshot.inc"\n\nstatic void air56_capture_begin(uint32_t now)\n{\n  AIR56_Tim1Begin(now);',
    )
    text = once(
        text,
        "    air56_vf_phase += air56_vf_increment;",
        """    if (air56_tim1_short && air56_lso_trace.active) { AIR56_Tim1Observe(); }
    air56_vf_phase += air56_vf_increment;""",
    )
    return text


def stage():
    if not __debug__ or OUT.exists():
        raise RuntimeError("Need assertions and a new output directory")
    assert fingerprint(BASE) == json.loads((BASE / "prebuild.json").read_bytes())
    assert (
        digest(PRIOR)
        == "606567d1c156d80b0ceca385f6b51f0364442b87e2912d94746bb9632d71c083"
    )
    copy_sources(BASE, OUT)
    shutil.copytree(
        BASE.with_name("air56_compact_pc") / "web_hmi",
        OUT / "web_hmi",
        dirs_exist_ok=True,
    )
    version_peers(OUT, OLD, PAIR)
    web = OUT / "web_hmi/server.py"
    text = web.read_text(encoding="utf-8")
    for old, new in (
        ("Uno 1603 и Nucleo 1604", "Uno 1605 и Nucleo 1606"),
        ("For the 1603/1604", "For the 1605/1606"),
        (".1603-1604.json", ".1605-1606.json"),
    ):
        text = once(text, old, new)
    compile(text, str(web), "exec")
    web.write_text(text, encoding="utf-8")
    shutil.copyfile(Path(__file__).with_name("air56_tim1_snapshot.inc"), OUT / INC)
    tasks = OUT / "Src/mc_tasks.c"
    text = tasks.read_text(encoding="utf-8")
    text = transform_tasks(text)
    tasks.write_text(text, encoding="utf-8")
    wire = OUT / WIRE
    text = replace_builds(wire.read_text(encoding="utf-8"), OLD, PAIR)
    text = once(
        text, "PAGE_NONE, PAGE_TL_EVENT", "PAGE_NONE, PAGE_TIM1_DIAG, PAGE_TL_EVENT"
    )
    text = once(
        text,
        "air56_page_kind(uint16_t number)\n{",
        "air56_page_kind(uint16_t number)\n{\n    if (AIR56_Tim1Page(number) >= 0) return PAGE_TIM1_DIAG;",
    )
    text = once(
        text,
        "        else if (kind == PAGE_TL_EVENT)",
        "        else if (kind == PAGE_TIM1_DIAG) { AIR56_Tim1Export(p + 7, air56_page); }\n        else if (kind == PAGE_TL_EVENT)",
    )
    wire.write_text(text, encoding="utf-8")
    (OUT / "prebuild.json").write_text(
        json.dumps({**fingerprint(OUT), INC: digest(OUT / INC)}, indent=2)
    )


if __name__ == "__main__":
    stage()
    build_images(OUT)
    shutil.copyfile(OUT / "build/uno/UNOQ_MOTOR.ino.elf-zsk.bin", OUT / "image" / UNO)
    print(PAIR, OUT)
