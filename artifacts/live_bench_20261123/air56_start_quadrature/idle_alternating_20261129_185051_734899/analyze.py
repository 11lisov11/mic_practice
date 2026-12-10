"""Reconstruct 2 ms stationary-axis windows from the paired injected ADC ranks."""
import csv
import functools
import json
from pathlib import Path
import statistics
import struct
import sys

folder = Path(__file__).resolve().parent
root = next(parent for parent in folder.parents if (parent / "tools/read_air56_lso_capture.py").is_file())
sys.path.insert(0, str(root / "tools"))
from read_air56_lso_capture import AMP
from verify_air56_lso_timing_aspep import Firmware

fw = Firmware(next((folder.parent / "image").glob("*.elf")))
capture = folder.parent.parent / "foc_2346_5hz_20261129_183056_255980/capture"
axes = json.loads((capture / "axis_samples.json").read_text())
routes = {"UV": ("U1", "V2"), "VW": ("V1", "W2")}
zeros = dict(zip(routes["UV"] + routes["VW"], axes["stationary_plateau"]["used_offsets"] +
                 axes["next_period_vw"]["used_offsets"]))
gain = 1000 * AMP

@functools.lru_cache(None)
def id_counts(u, v):
    ab = (u & 65535) | ((v & 65535) << 16)
    stationary = fw.call("MCM_Park_Generic", fw.call("MCM_Clarke", ab), 0)
    return struct.unpack("<hh", struct.pack("<I", stationary))[1]

assert id_counts(102,16)==-78 and id_counts(-196,71)==30
samples = []
dt = []
groups = {key: [] for key in zeros}
for block in range(48):
    rows = list(struct.iter_unpack("<IHH", (folder / f"block_{block:02}.bin").read_bytes()))
    assert len(rows)==64
    for position,(ticks,a,b) in enumerate(rows):
        assert a%16==b%16==0 and 0<a<65520 and 0<b<65520
        pair = ("UV","VW")[(block + position) % 2]
        if position:
            gap = (ticks - rows[position-1][0]) % 2**32
            assert abs(gap - 10625) < 100
            dt.append(gap/170)
        samples.append((block,position,pair,ticks,a,b))
        if block < 24:
            for key,value in zip(routes[pair], (a,b)):
                groups[key].append(value)
with (folder/"raw_samples.csv").open("w", newline="") as f:
    w=csv.writer(f); w.writerow(("block","trigger","pair","read_DWT","ADC1_JDR","ADC2_JDR")); w.writerows(samples)
baseline = {k:round(statistics.mean(v)) for k,v in groups.items()}
def windows(offsets):
    out=[]
    for start in range(0,len(samples),32):
        summed={"UV":[], "VW":[]}
        for block,position,pair,ticks,a,b in samples[start:start+32]:
            k1,k2=routes[pair]
            x,y=offsets[k1]-a,offsets[k2]-b
            u,v=(x,y) if pair=="UV" else (-x-y,x)
            summed[pair].append(id_counts(u,v))
        uv,vw=[int(sum(summed[k])/16)*gain for k in ("UV","VW")]
        out.append((block, ("UV_first","VW_first")[block%2],uv,vw,vw-uv))
    return out

def stats(xs):
    return {"count":len(xs),"mean":statistics.mean(xs),"sd":statistics.pstdev(xs),"min":min(xs),"max":max(xs)}
motor=json.loads((capture/"start_pairs.json").read_text())
observed=(motor["last_direct_id_A"]-motor["last_reconstructed_id_A"])*1000
report=dict(samples=len(samples),interval_us=stats(dt),last_motor_difference_mA=observed,capture_offsets=zeros,
            diagnostic_offsets_first_half=baseline)
for name,offset in (("motor_zero",zeros),("fresh_zero_holdout",baseline)):
    rows=windows(offset)
    if name=="fresh_zero_holdout": rows=[row for row in rows if row[0]>=24]
    with (folder/(name+"_windows.csv")).open("w",newline="") as f:
        w=csv.writer(f);w.writerow(("block","order","Id_UV_mA","Id_VW_mA","VW_minus_UV_mA"));w.writerows(rows)
    report[name]={}
    for order in ("UV_first","VW_first"):
        subgroup=[r for r in rows if r[1]==order]; ds=[r[4] for r in subgroup]
        report[name][order]=dict(delta_mA=stats(ds),Id_UV_mA=stats([r[2] for r in subgroup]),
                                  Id_VW_mA=stats([r[3] for r in subgroup]),
                                  at_least_motor_delta=sum(v>=observed for v in ds))
print(json.dumps(report,indent=2)); (folder/"comparison.json").write_text(json.dumps(report,indent=2))
