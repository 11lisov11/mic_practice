"""Compile the production profile as C and check each tick without an ARM toolchain."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def executable(tmp_path_factory):
    compiler = shutil.which("gcc") or shutil.which("clang")
    if not compiler:
        pytest.skip("A host C compiler is required for the V/f header")
    path = tmp_path_factory.mktemp("vf_curve") / "curve.exe"
    code = r"""
#include "air56_vf_scurve.h"
#include <stdio.h>
int main(int argc, char **argv) {
    (void)argv;
    uint16_t t = 0;
    const bool long_profile = argc > 1;
    for (unsigned i = 1; i <= 11000; ++i) {
        uint16_t f = AIR56_VfNext(&t, long_profile);
        printf("%u %u\n", (unsigned)t, (unsigned)f);
    }
    t = UINT16_MAX;
    uint16_t f = AIR56_VfNext(&t, long_profile);
    return t != UINT16_MAX || f != (long_profile ? 50000 : 5000);
}
"""
    subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2",
                    "-I", ROOT/"tools", "-x", "c", "-", "-o", path],
                   input=code, text=True, check=True)
    return path


@pytest.mark.parametrize("target, end", [(5000,1500), (50000,10500)])
def test_ramp(executable, target, end):
    cmd = [executable, "long"] if target == 50000 else [executable]
    rows = subprocess.check_output(cmd, text=True).splitlines()
    points = [0]
    for i, row in enumerate(rows, start=1):
        t, value = map(int, row.split())
        assert t == min(i, end)
        points.append(value)
    steps = [b-a for a,b in zip(points,points[1:])]
    assert len(steps) == 11000 and min(steps) == 0 and max(steps) == 5
    assert max(abs(b-a) for a,b in zip(steps,steps[1:])) == 1
    assert steps[0] == steps[end-1] == 0
    assert points[250] == 234 and points[500] == 1250
    assert points[end-500] == target-1250
    assert all(points[n]+points[end-n] == target for n in range(end+1))
    assert all(f == target for f in points[end:])
