"""Stage the low-modulation startup change from the sealed 2342 image, offline."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import prepare_air56_torque_observer as release
from prepare_air56_start_pairs import DRIVER, ROOT, digest, replace

BASE = release.OUT
OUT = BASE.with_name("air56_start_pulses")
RUN = BASE.parent / "foc_2342_5hz_20261129_171610_425961"
NEW = (2026112343, 2026112344)
HEADER = DRIVER / "Inc/r3_2_g4xx_pwm_curr_fdbk.h"
SOURCE = DRIVER / "Src/r3_2_g4xx_pwm_curr_fdbk.c"


def prepare():
    saved = json.loads((BASE / "preserved_inputs_sha256.json").read_text())
    for file in RUN.rglob("*"):
        if file.is_file():
            saved[file.relative_to(ROOT).as_posix()] = digest(file)
    for path, expected in saved.items():
        assert digest(ROOT / path) == expected, path
    for name, expected in json.loads((BASE / "verification.json").read_text())["images_sha256"].items():
        assert digest(BASE / "image" / name) == expected
    for name in ("Src", "Inc", "STM32CubeIDE", "MCSDK_v6.4.2-Full", "Drivers", "UNOQ_MOTOR", "libraries", "web_hmi"):
        if not (OUT / name).exists():
            shutil.copytree(BASE / name, OUT / name, ignore=shutil.ignore_patterns("Debug", "Release", "__pycache__"))
    shutil.copyfile(BASE / "AIR56B2_profile.json", OUT / "AIR56B2_profile.json")
    (OUT / "preserved_inputs_sha256.json").write_text(json.dumps(saved, indent=2))
    header = (BASE / HEADER).read_text(encoding="utf8")
    anchor = "#define R3_2_G4XX_PWMNCURRFDBK_H"
    header = replace(header, anchor, anchor + """
/* Full low clamp plus one of two explicitly requested carrier shapes. */
#define AIR56_CLAMP_LONG  0x18U
#define AIR56_CLAMP_ZERO  0x28U""")
    driver = (BASE / SOURCE).read_text(encoding="utf8")
    driver = replace(driver, "const uint8_t shift = pHandle->StartClampEighths;", """const uint8_t mode = pHandle->StartClampEighths;
    const bool shaped = mode == AIR56_CLAMP_LONG || mode == AIR56_CLAMP_ZERO;
    const uint8_t shift = shaped ? 8U : mode;""")
    driver = replace(driver, "      pHdl->CntPhC -= offset;", """      pHdl->CntPhC -= offset;
      if (shaped)
      {
        /* Only the stationary +d cap has this small, V-low, U/W-high vector.
         * A malformed request must never publish a larger compare. */
        if (pHdl->CntPhB != 0U || pHdl->CntPhA > pHdl->CntPhC ||
            pHdl->CntPhC > pHandle->Half_PWMPeriod / 8U)
        {
          return MC_DURATION;
        }
        if (mode == AIR56_CLAMP_LONG)
        {
          pHdl->CntPhA *= 2U;
          pHdl->CntPhC *= 2U;
        }
        else
        {
          pHdl->CntPhA = pHdl->CntPhC = 0U;
        }
      }""")
    tasks = (BASE / "Src/mc_tasks.c").read_text(encoding="utf8")
    tasks = replace(tasks, "static volatile bool air56_start_q_enabled;", """static uint8_t air56_start_carrier;
static volatile bool air56_start_q_enabled;""")
    tasks = replace(tasks, "              air56_start_q_enabled = false;", "              air56_start_carrier = 0U;\n              air56_start_q_enabled = false;")
    tasks = replace(tasks, "    PWM_Handle_M1.StartClampEighths = air56_start_clamp_eighths;", """    uint8_t clamp = air56_start_clamp_eighths;
    if (clamp == 8U && !air56_start_q_enabled && FOCVars[M1].Vqd.q == 0 &&
        FOCVars[M1].Vqd.d == AIR56_FLUX_VOLTAGE_COUNTS(AIR56_NO_RESPONSE_V))
    {
      /* Zero, long, long, zero: UV and VW each see BOTH carrier shapes.
       * Four carriers have the same commanded volt-seconds as four ordinary ones. */
      clamp = air56_start_carrier == 1U || air56_start_carrier == 2U ?
          AIR56_CLAMP_LONG : AIR56_CLAMP_ZERO;
      air56_start_carrier = (air56_start_carrier + 1U) & 3U;
    }
    else { air56_start_carrier = 0U; }
    PWM_Handle_M1.StartClampEighths = clamp;""")
    tasks = replace(tasks, "    pwm.StartClampEighths = (uint8_t)(index % 9U);", """    pwm.StartClampEighths = (index % 4U == 0U) ? AIR56_CLAMP_LONG :
        (index % 4U == 2U) ? AIR56_CLAMP_ZERO : (uint8_t)(index % 9U);""")
    linker = Path("STM32CubeIDE/STM32G431RBTX_FLASH.ld")
    # Return zero-initialized diagnostic records to .bss. Keep all executable
    # sections, stack and heap reservations of the verified linker layout.
    record_section = ' __attribute__((section(".ccmram.air56_start_record")))'
    assert tasks.count(record_section) == 9
    tasks = tasks.replace(record_section, "")
    files = {HEADER: header, SOURCE: driver, Path("Src/mc_tasks.c"): tasks,
             linker: (BASE / linker).read_text()}
    for name in ("Inc/air56_lso_uno.inc", "web_hmi/server.py", "UNOQ_MOTOR/UNOQ_MOTOR.ino"):
        files[Path(name)] = (BASE / name).read_text(encoding="utf8")
    for path, content in files.items():
        for old, new in zip(release.NEW, NEW):
            content = content.replace(str(old), str(new))
        (OUT / path).write_text(content, encoding="utf8")


def build():
    project = OUT / "STM32CubeIDE"
    debug = project / "Debug"
    if not (debug / "makefile").is_file():
        subprocess.run([release.IDE/"stm32cubeidec.exe","--launcher.suppressErrors","-nosplash",
            "-application","org.eclipse.cdt.managedbuilder.core.headlessbuild","-data",OUT/"pc_workspace",
            "-import", project, "-build", release.NAME+"/Debug"], check=True, timeout=180)
    make = next((release.IDE/"plugins").glob("*externaltools.make.win32*/tools/bin/make.exe"))
    env = {**os.environ, "PATH":os.pathsep.join((str(release.BIN),str(make.parent),os.environ["PATH"]))}
    with (OUT/"build_make.log").open("w") as log:
        subprocess.run([make,"-j8",release.NAME+".elf"], cwd=debug, env=env, stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=180)
    image = OUT/"image"
    image.mkdir(exist_ok=True)
    elf = image/(release.NAME+".elf")
    shutil.copyfile(debug/elf.name, elf)
    for fmt, ext in (("binary",".bin"),("ihex",".hex")):
        subprocess.run([release.BIN/"arm-none-eabi-objcopy.exe","-O",fmt,elf,elf.with_suffix(ext)],check=True)


if __name__ == "__main__":
    prepare()
    build()
