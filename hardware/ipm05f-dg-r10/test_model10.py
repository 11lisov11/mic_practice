"""Standalone PC tests and optional object-only ARM build. Run audit10.py first."""

from pathlib import Path
from tempfile import TemporaryDirectory
import csv, os, subprocess, shutil
from itertools import product

if not __debug__:
    raise SystemExit("Use Python without -O")
base = Path(__file__).resolve().parent


def rows(file):
    with (base / "checks" / file).open(encoding="utf-8-sig") as f:
        return list(csv.reader(f, delimiter=";"))[1:]


cases = []


def check(fn, x, y, want, tol):
    expr = f"{fn}({x},{y})"
    if want is None:
        msg = f"!isnan({expr})"
    else:
        msg = f"!isfinite({expr}) || fabs({expr}-({want}))>{tol}"
    cases.append(f'if ({msg}) {{puts("failed {expr}");return 1;}}')


for v in rows("bus.csv"):
    check("mic_bus_v", v[5], 3.3, v[0], 0.003)
for row in rows("temperature.csv"):
    for h, t in zip((3.1, 3.3, 3.5), row[2:]):
        check("mic_temp_c", t, h, row[0], 0.003)
for i, h in product(range(451), (3.1, 3.3, 3.5)):
    node = (i / 940000 + h / 39022) / (1 / 940000 + 1 / 4120 + 1 / 39022)
    sample = node + (h - node) * 22 / 39022
    check("mic_bus_v", sample, h, i, 0.0003)
for i, z in product(range(-150, 151), (1.55, 1.65, 1.75)):
    check("mic_delta_a", z + 0.21 * i / 100, z, i / 100, 0.00001)
for fn, y in [("mic_temp_c", 3.3), ("mic_bus_v", 3.3), ("mic_delta_a", 1.65)]:
    for bad in ("NAN", "INFINITY", -1, 0, 0.249, 2.251, 3.3):
        check(fn, bad, y, None, 0)
    check(fn, 1.6, "NAN", None, 0)
for f in ["mic_temp_c", "mic_bus_v"]:
    for bad in (3.0, 3.6):
        check(f, 1.0, bad, None, 0)
with TemporaryDirectory(prefix="mic-analog-") as root:
    d = Path(root)
    src = base / "offline/analog7.c"
    cc = ["-std=c11", "-Wall", "-Wextra", "-Werror"]
    test = d / "test.c"
    test.write_text(
        '#include <stdio.h>\n#include "analog7.c"\nint main(void){\n'
        + "\n".join(cases)
        + "\nreturn 0;}\n",
        encoding="ascii",
    )
    exe = d / "test.exe"
    subprocess.run(
        [
            os.environ.get("CC", "gcc"),
            *cc,
            "-I",
            str(src.parent),
            str(test),
            "-lm",
            "-o",
            str(exe),
        ],
        check=True,
    )
    subprocess.run([str(exe)], check=True)
    print(len(cases), "native checks OK")
    arm = os.environ.get("ARM_CC") or shutil.which("arm-none-eabi-gcc")
    if arm:
        subprocess.run(
            [
                arm,
                *cc,
                "-O2",
                "-mcpu=cortex-m4",
                "-mthumb",
                "-mfpu=fpv4-sp-d16",
                "-mfloat-abi=hard",
                "-c",
                str(src),
                "-o",
                str(d / "analog7.o"),
            ],
            check=True,
        )
        print("Cortex-M4F object only OK")
    else:
        print("ARM object build skipped (set ARM_CC)")
