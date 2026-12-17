"""Build a V/f-only observation extension offline from 2345/2346."""

import json
import shutil
from pathlib import Path

import prepare_air56_start_pulses as builder
from prepare_air56_start_quadrature import OUT as BASE, digest

OUT = BASE.with_name("air56_vf_shadow")
NEW = (2026113001, 2026113002)
TOOLS = Path(__file__).resolve().parent


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Unexpected source at {old!r}")
    return text.replace(old, new)


def main():
    manifest = json.loads((BASE / "usb_install_manifest.json").read_text())
    assert all(
        digest(BASE / "image" / p) == h for p, h in manifest["images_sha256"].items()
    )
    for folder in (
        "Src",
        "Inc",
        "Drivers",
        "MCSDK_v6.4.2-Full",
        "STM32CubeIDE",
        "UNOQ_MOTOR",
        "libraries",
        "web_hmi",
    ):
        shutil.copytree(
            BASE / folder,
            OUT / folder,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("Debug", "__pycache__"),
        )
    shutil.copyfile(BASE / "AIR56B2_profile.json", OUT / "AIR56B2_profile.json")
    # Reuse the release's generated build rules, resolving references to the new tree.
    # No object code or dependencies from the prior build are copied.
    debug = Path("STM32CubeIDE/Debug")
    for file in (BASE / debug).rglob("*"):
        if (
            file.is_file()
            and (file.suffix in (".mk", ".list") or file.name == "makefile")
            and file.suffix != ".elf"
        ):
            if file.suffix == ".list" and file.name != "objects.list":
                continue
            out = OUT / file.relative_to(BASE)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(
                file.read_text()
                .replace(str(BASE), str(OUT))
                .replace(BASE.as_posix(), OUT.as_posix())
            )
    shutil.copyfile(TOOLS / "air56_vf_shadow.inc", OUT / "Inc/air56_vf_shadow.inc")
    path = OUT / "Src/mc_tasks.c"
    text = path.read_text(encoding="utf8")
    key = "void TSK_SetChargeBootCapDelayM1(uint16_t hTickCount);"
    text = once(text, key, '#include "air56_vf_shadow.inc"\n\n' + key)
    key = "              air56_vf_millihz = 0;"
    text = once(
        text,
        key,
        "              if (air56_algorithm == AIR56_MODE_VF) { AIR56_ShadowBegin(); }\n"
        + key,
    )
    key = "    FOCVars[M1].hElAngle = angle;\n    FOCVars[M1].Valphabeta = AIR56_VfVoltage"
    text = once(
        text,
        key,
        "    AIR56_ShadowStep(measured, FOCVars[M1].Ialphabeta, FOCVars[M1].Valphabeta);\n"
        + key,
    )
    key = "    const uint32_t vf_begin = DWT->CYCCNT;"
    text = once(
        text,
        key,
        """    /* Exercise the observation + record path before arming, using the test bus. */
    air56_shadow.observer = lso;
    air56_shadow.speed_pi = speed;
    air56_shadow.observer.fPI = &air56_shadow.speed_pi;
    air56_shadow.observer.pFOCVars = &air56_shadow.feedback;
    air56_shadow.carrier = air56_shadow.next_carrier - 1U;
    air56_shadow.count = 0U;
"""
        + key,
    )
    key = "    code |= PWMC_SetPhaseVoltage(&pwm._Super,\n        AIR56_VfVoltage"
    text = once(
        text,
        key,
        "    AIR56_ShadowStep(measured, MCM_Clarke(measured), foc.Valphabeta);\n" + key,
    )
    key = "    const uint32_t vf_cycles = DWT->CYCCNT - vf_begin;"
    text = once(
        text,
        key,
        key
        + "\n    air56_shadow.count = 0U; /* Synthetic DWT records never enter the upload. */",
    )
    path.write_text(text, encoding="utf8")
    for name in (
        "Inc/air56_lso_uno.inc",
        "UNOQ_MOTOR/UNOQ_MOTOR.ino",
        "web_hmi/server.py",
    ):
        path = OUT / name
        text = (
            path.read_text(encoding="utf8")
            .replace("2026112345", str(NEW[0]))
            .replace("2026112346", str(NEW[1]))
        )
        if name.endswith(".inc"):
            key = "    const bool q_page ="
            text = once(
                text,
                key,
                """    const bool shadow_page = air56_page >= 274U && air56_page < 290U &&
        (unsigned)(air56_page - 274U) < air56_shadow.count &&
        air56_shadow.epoch_ms == air56_lso_trace.start_ms;
"""
                + key,
            )
            text = once(
                text, "(q_page || clamp_page", "(shadow_page || q_page || clamp_page"
            )
            text = once(
                text,
                "if (q_page) { memcpy",
                "if (shadow_page) { memcpy(p + 7, &air56_shadow.records[air56_page - 274U], 32); }\n        else if (q_page) { memcpy",
            )
            text = once(text, "page_index <= 273U", "page_index <= 289U")
        elif name.endswith(".ino"):
            text = once(text, "g_ma_value <= 273U", "g_ma_value <= 289U")
            text = once(text, "page>273U", "page>289U")
        else:
            text = once(text, "int(page[2]) <= 273", "int(page[2]) <= 289")
        path.write_text(text, encoding="utf8")
    builder.OUT = OUT
    builder.build()


if __name__ == "__main__":
    main()
