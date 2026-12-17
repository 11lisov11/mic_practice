"""Offline analysis of paired UH/UL, VH/VL, WH/WL and SD in Saleae binary v0."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import numpy as np


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(d):
    meta=json.loads((d/"raw.json").read_bytes())
    require(meta["labels"][:7]==["UH","UL","VH","VL","WH","WL","SD"] and meta["detached"],"wrong pinout")
    rate=meta["rate"]
    channels=[]
    for i,c in enumerate(meta["channels"][:7]):
        path=d/f"digital_{i}.bin"
        require(sha(path)==c["sha256"],path.name)
        sig,v,kind,init,start,end,count=struct.unpack_from("<8sIIIddQ",path.read_bytes())
        times=np.fromfile(path,dtype="<f8",offset=44)
        require(sig==b"<SALEAE>" and v==kind==0 and init==(i==6) and
                count==len(times)==c["edges"] and count%2==0 and np.all(np.diff(times)>0)
                and np.all((times>=start)&(times<=end)),path.name)
        channels.append(np.rint(times*rate).astype(np.int64))
    return channels,rate


def reference():
    # 500 Hz medium task and 16 kHz modulation from the short 1608 profile.
    n=np.minimum(1500,np.arange(1,2001,dtype=np.int64))
    edge=lambda x:(x**3*(1000-x)+25000000)//50000000
    mhz=np.repeat(np.where(n<500,edge(n),np.where(n<=1000,5*n-1250,5000-edge(1500-n))),32)
    phase=((np.cumsum(mhz*67109//250)>>16)%65536)*np.pi/32768
    return mhz/1000,phase


def process(d):
    e,rate=read(d)
    log=struct.unpack("<16I",(d/"result.bin").read_bytes())
    # log[14] is sampled immediately after the write, before the in-loop
    # synchronous MOE checks. Require the exact output-enabled instrument
    # (code 112 on any missing MOE) and independently count physical edges.
    require(sha(d/"instrument.bin")=="b1f24eec53d62eea7a3b53f7d97dcd47775377754bb32a60a3e5816340e8c306",
            "wrong instrument")
    require(log[:4]==(0x160805aa,0,64000,5000) and log[5]==0x2393c72 and
            log[6]&384==0 and log[14]&~0x8000==0x2393c72,"incomplete test or Break")
    require(sha(d/"flash_pre.bin")==sha(d/"flash_post.bin") and (d/"flash_pre.bin").stat().st_size==131072,
            "flash discrepancy")
    require(all(len(x)==128002-2*(i%2) for i,x in enumerate(e[:6])),"missing or extra edge")
    # H pulses straddle the carrier boundary. Retain the partial first/last
    # pulses for gap checks but exclude them from duty/phase fitting.
    period=float(np.mean([np.mean(np.diff(x[::2])) for x in e[1:6:2]]))
    carrier=rate/period
    pairs={}
    for i,phase in enumerate("UVW"):
        hi,lo=e[2*i:2*i+2]
        g1=lo[::2]-hi[1:-1:2]
        g2=hi[2::2]-lo[1::2]
        gaps=np.r_[g1,g2]
        periods=np.diff((lo[1::2]+lo[::2])/2)
        pairs[phase]=dict(gaps=len(gaps),overlaps=int((gaps<0).sum()),zero_gaps=int((gaps==0).sum()),
            min_gap_us=float(gaps.min()*1e6/rate),max_gap_us=float(gaps.max()*1e6/rate),
            mean_gap_us=float(gaps.mean()*1e6/rate),max_period_error_samples=float(np.abs(periods-period).max()))
    q=e[6].reshape(-1,2)
    start=min(x[0] for x in e[:6])
    stop=max(x[-1] for x in e[:6])
    simultaneous=np.logical_and.reduce([np.isin(q[:,0],h[1::2]) for h in e[:6:2]])
    dips=dict(count=len(q),same_sample_as_three_falling_highs=int(simultaneous.sum()),
              one_sample=int(np.sum(q[:,1]-q[:,0]==1)),sample_ns=1e9/rate,
              first_s=float((q[0,0]-start)/rate) if len(q) else None,
              last_s=float((q[-1,0]-start)/rate) if len(q) else None)
    if len(q):
        np.savetxt(d/"sd.csv",np.c_[(q[:,0]-start)/rate,q[:,0]/rate,q[:,1]-q[:,0],simultaneous],
                   delimiter=",",header="from_pwm_s,from_capture_s,samples,same_as_UH_VH_WH_fall",comments="",
                   fmt=["%.9f","%.9f","%d","%d"])
    duty=np.stack([(x[1::2]-x[::2])[1:-1] for x in e[:6:2]])/period
    balanced=duty-duty.mean(axis=0)
    z=balanced[0]+1j*(balanced[1]-balanced[2])/np.sqrt(3)
    ts=np.arange(len(z))/carrier
    f,angle=reference()
    f,angle=f[:len(z)],angle[:len(z)]
    phase_error=np.angle(z*np.exp(-1j*(angle-np.pi/2)))*180/np.pi
    steady=slice(48000,None)
    freq=np.polyfit(ts[steady],np.unwrap(np.angle(z[steady])),1)[0]/(2*np.pi)
    ph=np.angle(np.mean(balanced[:,steady]*np.exp(-1j*angle[steady]),axis=1),deg=True)
    offsets=(ph-np.roll(ph,-1))%360
    v=320*(balanced-np.roll(balanced,-1,axis=0))
    rms=np.sqrt(np.mean(v[:,steady]**2,axis=1))
    # No phase fit at near-zero modulation. Average the complex vector before
    # comparing its magnitude with the ideal short-profile envelope.
    step=160
    avg=lambda x:x[:(len(x)//step)*step].reshape(-1,step).mean(axis=1)
    envelope=avg(z*np.exp(-1j*(angle-np.pi/2)))*320
    table=np.c_[avg(ts),avg(f),avg(f)*3,np.abs(envelope),np.angle(envelope,deg=True)]
    np.savetxt(d/"ramp.csv",table,delimiter=",",header="t_s,reference_Hz,ideal_peak_V_320,measured_duty_scaled_to_320_peak_V,phase_error_deg",
               fmt="%.7f",comments="")
    results=dict(capture_sha256=sha(d/"logic.sal"),flash_sha256=sha(d/"flash_post.bin"),
       instrument_sha256=sha(d/"instrument.bin"),flash_equal=True,rate_hz=rate,carriers=log[2],
       immediate_moe_readback=bool(log[14]&0x8000),moe_in_loop_checks=log[2],
       first_edge_s=float(start/rate),last_edge_s=float(stop/rate),duration_s=float((stop-start)/rate),
       carrier_hz=carrier,plateau_hz=float(freq),lag_UV_VW_WU_deg=offsets.tolist(),
       ideal_UV_VW_WU_rms_at_320V=rms.tolist(),pairs=pairs,SD=dips,break_latched=False,
       max_10ms_peak_error_scaled_V=float(np.max(abs(table[:,3]-table[:,2]))),
       max_10ms_phase_error_deg_above_1Hz=float(abs(table[table[:,1]>=1,4]).max()),
       final_frequency_reference_hz=float(f[-1]),mean_duty_percent=(100*duty[:,steady].mean(axis=1)).tolist(),
       plateau_phase_error_deg_p99=float(np.percentile(abs(phase_error[steady]),99)))
    (d/"analysis.json").write_text(json.dumps(results,indent=2))
    print(json.dumps(results,indent=2))
    return e,rate,ts,balanced,table,results


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    process(parser.parse_args().directory)
