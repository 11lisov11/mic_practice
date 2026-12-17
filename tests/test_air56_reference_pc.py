"""Arithmetic of the offline comparison, independent of boards and Unicorn."""
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from audit_air56_reference_pc import independent_result, variants, vf_reference


def test_vf_law_uses_peak_phase_volts_and_absolute_electrical_frequency():
    assert vf_reference(9.995) == vf_reference(-9.995) == 20
    assert vf_reference(10) == pytest.approx(math.tau * 10 * .157699)
    assert vf_reference(10, flux=.5717009) == pytest.approx(35.921, abs=.001)
    assert vf_reference(50, flux=.5717009, rated_rms=127.017059) == 160
    assert vf_reference(200) == pytest.approx(110 * 1.4142)


@pytest.mark.parametrize("step", [(78, 77), (-8, -67), (-80, -80), (4, -4), (0, 0)])
def test_projection_keeps_baseline_and_brackets_half_lsb(step):
    before = 2077, 1991
    x, y = step
    after = before[0]+x, before[1]+y
    cases = list(variants(before, after))
    assert cases[:4] == [("recorded", after), ("hold", before),
                         ("adc1_only", (after[0], before[1])),
                         ("adc2_only", (before[0], after[1]))]
    for name, sign in (("common", 1), ("difference", -1)):
        deltas = [(a-before[0], b-before[1]) for kind, (a,b) in cases if kind == name]
        assert all(u == v*sign for u,v in deltas)
        assert [u for u,v in deltas] == sorted({math.floor((x+sign*y)/2), math.ceil((x+sign*y)/2)})


def test_adc2_change_alone_recreates_the_sector_five_crossing():
    cases = dict(variants((2142, 1985), (2134, 1918)))
    def trips(name):
        return independent_result("UV", (33079, 33051, 33074), cases[name])[0]
    assert trips("recorded") and trips("adc2_only")
    assert not trips("adc1_only") and not trips("hold")


def test_vector_only_trip_and_phase_mapping():
    zeros = 33117, 33085, 33093
    codes = 2075, 2189
    u, w = zeros[0] - 16*codes[0], zeros[2] - 16*codes[1]
    assert max(map(abs, (u, w, -u-w))) < 2252
    tripped, norm = independent_result("UW", zeros, codes)
    assert tripped and norm == pytest.approx(1.3662, abs=.0001)
    assert independent_result("WU", zeros, codes[::-1]) == (tripped, norm)
