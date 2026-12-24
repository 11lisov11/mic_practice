"""Read a calibrated export only. Never opens a communication port."""
import argparse
import csv
import json
import math
from pathlib import Path


def audit(records, period_s, topology):
    if not math.isfinite(period_s) or period_s <= 0 or topology not in ("three_wire","open"):
        raise ValueError("explicit positive period and topology required")
    n = 0
    squares = [0.,0.,0.]
    peak = [0.,0.,0.]
    first = previous = None
    zero2 = 0.
    for row in records:
        if row["valid"] != "1":
            raise ValueError("invalid sample")
        t = float(row["time_s"])
        abc = [float(row[f"i_{p}_a"]) for p in "abc"]
        if not all(math.isfinite(x) for x in [t,*abc]):
            raise ValueError("nonfinite sample")
        if previous is not None and not math.isclose(t-previous, period_s, rel_tol=1e-5, abs_tol=1e-12):
            raise ValueError("duplicate, missing sample or incompatible time grid")
        if n==0:
            first=t
        previous=t
        n+=1
        for j, x in enumerate(abc):
            squares[j]+=x*x
            peak[j]=max(peak[j],abs(x))
        zero2+=(sum(abc)/3.)**2
    if n<2:
        raise ValueError("insufficient data")
    return dict(topology=topology,n=n,first_s=first,last_s=previous,period_s=period_s,
                rms_samples_a=[math.sqrt(x/n) for x in squares],peak_samples_a=peak,
                rms_common_component_a=math.sqrt(zero2/n),
                pooled_rms_samples_a=math.sqrt(sum(squares)/(3*n)))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("csv_file",type=Path)
    p.add_argument("--period-s",type=float,required=True)
    p.add_argument("--topology",choices=["open","three_wire"],required=True)
    a=p.parse_args()
    with a.csv_file.open(encoding="utf-8-sig",newline="") as f:
        records=csv.DictReader(f)
        if records.fieldnames != ["time_s","i_a_a","i_b_a","i_c_a","valid"]:
            p.error("expected time_s,i_a_a,i_b_a,i_c_a,valid with calibrated amperes")
        print(json.dumps(audit(records,a.period_s,a.topology),indent=2,allow_nan=False))
