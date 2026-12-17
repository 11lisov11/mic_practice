"""Bound the effect of zero errors on the seven archived final samples, offline."""
import json

from audit_air56_vf_trip_math import analyze, inspect_run
from prepare_air56_start_guard import OUT, ROOT

LIMIT = 2252


def feasible(a, b, error):
    """Can any independent integer zero changes up to error avoid this trip?"""
    for x in range(max(-LIMIT, a-error), min(LIMIT, a+error)+1):
        low = max(b-error, -LIMIT, -LIMIT-x)
        high = min(b+error, LIMIT, LIMIT-x)
        if low <= high:
            # At fixed x the quadratic is minimized at y = -x/2.
            y = max(low, min(high, (-x)//2))
            if 4*(x*x + x*y + y*y) <= 3*LIMIT*LIMIT:
                return True
    return False


def sensitivity():
    proof = json.loads((OUT/"pc_verification.json").read_bytes())
    assert proof["passed"] and proof["hardware_commands"] == 0
    guards = proof["adc_guards"]
    synthetic = max(abs(x-y) for x,y in zip(guards["before_stale"],guards["corrected"], strict=True))
    result = []
    for path in sorted((ROOT/"artifacts").glob("*/vf*2026121[23]_*/capture/capture_pages.zip")):
        run = inspect_run(path)
        if not run["software_trip"]:
            continue
        row = analyze(path,run)
        assert proof["software_trips"][str(row["native"])]["archive"] == row["sha256"]
        phase = row["final"]["phase_counts"]
        a,b = (phase["UVW".index(p)] for p in row["channels"])
        lo,hi = 0,max(abs(a),abs(b))
        while hi-lo > 1:
            mid = (lo+hi)//2
            if feasible(a,b,mid):
                hi = mid
            else:
                lo = mid
        assert feasible(a,b,hi) and not feasible(a,b,lo)
        result.append(dict(build=row["native"], pair="".join(row["channels"]),
                           minimum_max_offset_change_counts=hi,
                           trips_for_all_synthetic_variations=hi>synthetic))
    assert len(result)==7
    return dict(synthetic_max_error_counts=synthetic, units="left-aligned counts, 16 per 12-bit code",
                is_physical_bound=False, hardware_commands=0,
                results=sorted(result,key=lambda r:r["build"]))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable validation assertions")
    report=sensitivity()
    (OUT/"zero_sensitivity.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report))

