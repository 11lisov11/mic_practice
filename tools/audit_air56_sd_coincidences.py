"""Count D6 transitions per switching opportunity, never connect to the target."""
from pathlib import Path
import hashlib
import json
import struct
import numpy as np

ROOT = Path(__file__).resolve().parents[1]/"artifacts"
GROUPS = ROOT/"air56_sd_groups_1224"
SOURCE = GROUPS/"sd_comparison_25d6b9b75201.json"


def read_edges(folder, i):
    path = folder / f"digital_{i}.bin"
    with path.open("rb") as file:
        magic, version, kind, initial, start, end, size = struct.unpack("<8sIIIddQ", file.read(44))
    assert magic==b"<SALEAE>" and version==kind==start==0 and end>0
    ticks=np.rint(np.fromfile(path, "<f8", offset=44)*12_000_000).astype(np.int64)
    assert len(ticks)==size and not size%2 and np.all(np.diff(ticks)>0)
    return initial,ticks


def count(folder, source):
    assert source["validated_complete"] and source["samples_per_second"]==12_000_000
    assert hashlib.sha256((folder/"logic.sal").read_bytes()).hexdigest()==source["sha256"]
    r=json.loads((folder/"result.json").read_bytes())
    assert r["nonce"]==json.loads((folder/"handshake.json").read_bytes())["nonce"]
    assert r["completed"]==r["nonce"]^0x454E4432 and not (r["cfsr"] or r["hfsr"] or r["reason"])
    periods=r["frames"]
    assert r["exti8_count"]+bool(r["pending_end"]&256)==periods==source["periods"]
    assert r["imr_end"] & r["falling_end"] & 0x140 == 0x140
    assert not (r["sr"]&0x180 or r["exti6_count"] or r["pending_end"]&64)
    initial,sd=read_edges(folder,6)
    assert initial==1 and len(sd)==2*source["d6_total"] and np.all(sd[1::2]-sd[::2]==1)
    events=sd[::2]
    high={}
    for i in (0,2,4):
        h0,h=read_edges(folder,i)
        l0,l=read_edges(folder,i+1)
        if i==0 and len(h)!=2*periods:
            assert source["d0_signal"]=="unverified"
            continue
        assert h0==l0==0 and len(h)==2*periods and len(l) in (len(h),len(h)+2)
        gaps=np.r_[h[::2]-l[1::2][:periods], l[2::2]-h[1::2][:len(l[2::2])]]
        assert (gaps>=16).all() and (gaps<=17).all()
        high[i]=h
    rows={}
    matches=np.zeros(len(events),dtype=int)
    for sign,offset in (("rise",0),("fall",1)):
        times=np.unique(np.concatenate([v[offset::2] for v in high.values()]))
        masks=np.zeros(len(times),dtype=np.uint8)
        for i,v in high.items():
            masks[np.searchsorted(times,v[offset::2])] |= 1<<i
        indices=np.searchsorted(times,events)
        same=(indices<len(times)) & (times[indices.clip(max=len(times)-1)]==events)
        matches+=same
        hits=masks[indices[same]]
        for m in np.unique(masks):
            name="+".join(f"D{i}" for i in high if m & (1<<i))
            rows[sign+" "+name]=[int(np.count_nonzero(masks==m)),int(np.count_nonzero(hits==m))]
    assert np.all(matches==1)
    return dict(capture=folder.name,periods=periods,channels=list(high),events=len(events),
                exti6=0,break_seen=False,counts=rows)


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    records=[]
    for key,source in json.loads(SOURCE.read_bytes()).items():
        if isinstance(source,dict) and "capture" in source:
            directory=ROOT/"air56_sd_edges_1224" if key=="vf" else GROUPS
            records.append(count(directory/source["capture"],source))
    assert len(records)==4
    totals={}
    for row in records:
        if row["channels"] != [0,2,4]:
            continue
        for key,(n,hits) in row["counts"].items():
            entry=totals.setdefault(key,[0,0])
            entry[0]+=n
            entry[1]+=hits
    print(json.dumps(totals,indent=2))
    report=dict(scope="Isolated 1224 archives at 12 MS/s. Exact sample coincidence, no causal inference.",
                columns=["distinct switching samples","D6 falls on the same sample"],
                three_verified_high_channels=totals,records=records,hardware_commands=0)
    dst=ROOT/"air56_passive_logic_1506"/"sd_coincidences.json"
    dst.parent.mkdir(exist_ok=True,parents=True)
    if not dst.exists():
        with dst.open("x") as f:
            json.dump(report,f,indent=2)
    assert json.loads(dst.read_bytes())==report


if __name__=="__main__":
    main()
