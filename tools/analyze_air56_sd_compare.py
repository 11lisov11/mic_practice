"""Read the detached Saleae recordings and the two independent PA6 monitors."""
from pathlib import Path
import json
import struct
from collections import Counter
import numpy as np
from analyze_air56_saleae_ramp import require, sha, read

ROOT=Path(__file__).resolve().parents[1]/"artifacts"
OUT=ROOT/"air56_sd_compare_1608"
REF=ROOT/"air56_saleae_ramp_1608/20261216_160759_673344"
ACTIVE="afc8a33c117ed34d0d0b57bb2f4e181ceaa0cc57943808685f6e95306d42dade"
OFF="1311e88180eeddc627dcfea5f1acc84166aebe23eb50b47c6bd0350bf89b2adb"


def run(d):
    x,hz=read(d)
    m=json.loads((d/"raw.json").read_bytes())
    q=x[6].reshape(-1,2)
    pwm_visible=all(len(h)>9000 for h in x[:6])
    evidence=dict(directory=d.name,rate_hz=hz,recording=sha(d/"logic.sal"),sd_low_events=len(q),
                  sd_width_samples=dict(Counter(map(int,q[:,1]-q[:,0]))),pwm_visible=pwm_visible)
    if pwm_visible:
        frames=64000 if d==REF else 4800
        require(all(len(y)==frames*2+2-2*(i%2) for i,y in enumerate(x[:6])),"Unexpected edge count")
        gaps=np.concatenate([np.r_[l[::2]-h[1:-1:2],h[2::2]-l[1::2]]
                             for h,l in zip(x[0:6:2],x[1:6:2])])
        evidence.update(gaps=len(gaps),minimum_gap_ns=float(gaps.min()*1e9/hz),
                        maximum_gap_ns=float(gaps.max()*1e9/hz),nonpositive=int((gaps<=0).sum()),
                        carrier_hz=float(hz/np.mean([np.mean(np.diff(l[::2])) for l in x[1:6:2]])))
        falls=[h[1::2] for h in x[:6:2]]
        on_fall=np.logical_and.reduce([np.isin(q[:,0],h) for h in falls])
        index=np.searchsorted(falls[0],q[:,0])
        evidence.update(simultaneous_falls=int(on_fall.sum()),
            intervals_in_carriers=dict(Counter(map(int,np.diff(index)))),
            common_falls=int(np.logical_and.reduce([np.isin(falls[0],h) for h in falls[1:]]).sum()))
        if len(q):
            evidence.update(first_ms=float((q[0,0]-x[0][0])*1e3/hz),last_ms=float((q[-1,0]-x[0][0])*1e3/hz))
    require((d/"flash_pre.bin").read_bytes()==(d/"flash_post.bin").read_bytes()
            and sha(d/"flash_post.bin")==sha(REF/"flash_pre.bin"),"Flash identity")
    if d==REF:
        evidence.update(outputs=True,original=True)
        return evidence
    active=m["outputs"]
    r=struct.unpack("<28I",(d/"result.bin").read_bytes())
    track=np.fromfile(d/"track.bin",dtype=np.uint8)
    require(sha(d/"instrument.bin")== (ACTIVE if active else OFF),"Instrument")
    require(r[:4]==(0x160805aa,0,4800,57) and len(track)==4800 and r[5]==0x2393c72
            and r[8:14]==(0x2393c72,0x201,0x120,0x6868,0x7868,5312) and r[6]&384==0,"Timer evidence")
    require(r[18]&320==r[19]&320==320 and (r[20]>>12)&3==2 and (r[21]>>24)&15==6
            and r[22]&0xf00==0 and r[23]&15==0 and r[25]>0,"Pin mapping")
    counts=[int(np.count_nonzero(track&(1<<i))) for i in range(6)]
    require(counts[:2]==list(r[26:28]) and counts[1]==counts[5]==(4800 if active else 0)
            and counts[3]==counts[4]==4800,"Control channel mismatch")
    evidence.update(outputs=active,carriers=r[2],id_reads=r[24],min_reads=r[25],
                    pa6_exti_frames=counts[0],pa6_idr_low_frames=counts[2],
                    pa8_exti_frames=counts[1],break_seen=False,flash_unchanged=True)
    for name in ("before","after"):
        s=json.loads((d/(name+".json")).read_bytes())
        require(s["state"]=="SAFE" and not s["pwm"] and s["bp_vdc"]<=2 and not s["hmi_hv_armed"]
                and s["fw_build"]==2026121607 and s["mc_fw_build"]==2026121608,"Bench state")
    return evidence


if __name__=="__main__":
    results=[run(REF)]+[run(d) for d in sorted(OUT.glob("2026*")) if (d/"after.json").exists()]
    for a in results:
        print({k:v for k,v in a.items() if k not in ("recording",)})
    (OUT/"comparison.json").write_text(json.dumps(results,indent=2))
