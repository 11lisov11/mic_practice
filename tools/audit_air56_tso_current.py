"""Read the saved 1608 OFF RAM snapshot and compare direct shunt differences, offline."""
import csv
from collections import Counter
import hashlib
import json
from pathlib import Path
import zipfile

import numpy as np
from read_air56_lso_capture import decode, page_data, decode_axis_sample, AMP

ROOT = Path(__file__).resolve().parents[1]
AR = ROOT / "artifacts"
OUT = AR / "air56_tso_current_review"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stats(x, y):
    return dict(n=len(x), correlation=float(np.corrcoef(x, y)[0,1]),
                sigma_diff_adc=float(np.std(x-y)), sigma_sum_adc=float(np.std(x+y)))


def phase_fit(t, idx, phases):
    # Regress only the difference of the two channels that were directly sampled.
    # Per-pair intercepts remove apparent DC due to different polarization offsets.
    # A balanced sinusoid is an estimate, not an external current measurement.
    x = np.take_along_axis(phases, idx, axis=1)
    delta = (x[:,0]-x[:,1])*AMP
    template = np.exp(2j*np.pi*(5*t[:,None] - idx/3))
    basis = template[:,0]-template[:,1]
    pair = idx.sum(axis=1)-1
    design = np.column_stack([np.eye(3)[pair],basis.real,basis.imag])
    w,_,rank,_ = np.linalg.lstsq(design,delta,rcond=None)
    assert rank==5
    return dict(phase_rms_mA=float(np.linalg.norm(w[-2:])*1000/np.sqrt(2)),
                residual_difference_rms_mA=float(np.std(delta-design@w)*1000))


def analyze(archive, reference):
    assert sha(archive)==reference["archive"]
    with zipfile.ZipFile(archive) as z:
        data=z.read("capture.bin")
        meta,rows=decode(data)
        def page(number):
            return page_data(z.read(f"page_{number:03d}.bin"),number,meta["start_ms"]&65535)[1]
        assert b"".join(page(i) for i in range(1+(len(rows)+1)//2))[:len(data)]==data
        boot=decode_axis_sample(page(270),meta["start_ms"])
    assert boot["sector"] in (4,5)
    plateau=reference["native"]!=1606
    a=np.asarray(rows)
    t=a[:,0]/170000000
    keep=((t>=3.1)&(t<4.9)) if plateau else (t<1.84)
    t=t[keep]
    ab=a[keep,1:3]
    abc=np.column_stack([ab,-ab.sum(axis=1)])
    # Left-aligned raw conversions have four zero low bits. Check the three
    # signatures are distinct, and U and W have consistent residues across pairs.
    u,v=[k%16 for k in boot["used_offsets"]]
    uv=(abc[:,0]%16==u)&(abc[:,1]%16==v)
    uw=(~uv)&(abc[:,0]%16==u)
    vw=~(uv|uw)
    tags=np.column_stack([uv,uw,vw])
    assert np.unique(abc%16,axis=0).shape==(3,3) and np.unique(abc[~uv,2]%16).size==1
    idx=np.array([[0,1],[0,2],[1,2]])[tags.argmax(axis=1)]
    result=dict(run=archive.parents[1].name,archive_sha256=sha(archive),n=len(t),
                plateau=plateau,pairs={},pre_pwm_uv_offsets_adc=[x/16 for x in boot["used_offsets"]])
    for mask,(i,j),name in zip((uv,uw,vw),[(0,1),(0,2),(1,2)],["UV","UW","VW"]):
        x,y=abc[mask,i],abc[mask,j]
        assert len(set(x%16))==len(set(y%16))==1
        result["pairs"][name]=stats(x/16,y/16)
    if plateau:
        assert len(t)==180 and np.all(tags==np.tile(tags[:20],(9,1)))
        assert np.max(abs(np.diff(t)-.01))<.00015
        result["fit"]=phase_fit(t,idx,abc)
        # Known input, different DC offsets for each phase and arbitrary equal noise.
        desired=np.sqrt(2)*.25*np.cos(2*np.pi*(5*t[:,None]-np.arange(3)/3))/AMP
        synthetic=desired+np.arange(3)*50+np.sin(t[:,None]*3100)*700
        assert abs(phase_fit(t,idx,synthetic)["phase_rms_mA"]-250)<1e-8
        result["per_period_mA"]=[phase_fit(t[k:k+20],idx[k:k+20],abc[k:k+20])["phase_rms_mA"]
                                 for k in range(0,len(t),20)]
    return result


def step_test():
    from prepare_air56_adc_window import ELF
    from verify_air56_lso_timing_aspep import Firmware
    from unicorn import UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ

    binary=ELF.with_suffix(".bin").read_bytes()
    assert (OUT/"attached_20261216_172019_618717/image.bin").read_bytes().startswith(binary)
    f=Firmware(ELF)
    adc=0x50000000
    f.cpu.mem_map(adc,4096)
    f.put(adc+0x30,0x8080)
    # Model EOC/DR only. The ELF must select the right channel and trigger each conversion.
    launches=[]
    values={2:50400,8:21008}
    def start(cpu,access,addr,size,value,user):
        if value&4:
            sqr=f.get(adc+0x30)
            assert sqr&15==0
            launches.append((sqr>>6)&31)
    def complete(cpu,access,addr,size,value,user):
        if launches:
            f.put(adc+0x40,values[launches[-1]])
            f.put(adc+8,0)
            f.put(adc,4)
    f.cpu.hook_add(UC_HOOK_MEM_WRITE,start,begin=adc+8,end=adc+8)
    f.cpu.hook_add(UC_HOOK_MEM_READ,complete,begin=adc,end=adc)
    for channel,name in [(8,"TempRegConv_M1"),(2,"VbusRegConv_M1")]*4:
        raw=f.call("RCM_ExecRegularConv",f.sym[name])
        assert raw==values[channel] and launches[-1]==channel
    assert launches==[8,2]*4
    handle=f.sym["TempSensor_M1"]
    f.put(handle+2,10245,"H")
    results={}
    for raw in [21008,10240]:
        by_tick={}
        first=None
        start=f.call("NTC_GetAvTemp_C",handle)
        for n in range(1,2001):
            assert f.call("NTC_CalcAvTemp",handle,raw)==0
            c=f.call("NTC_GetAvTemp_C",handle)
            if first is None and c!=start:
                first=n
            if n in [2,20,100,200,500,1000,2000]:
                by_tick[n//2]=[f.get(handle+2,"H"),c]
        results[raw]=dict(initial=start,first_change_tick=first,nominal_ms_filtered_and_old_c=by_tick)
    assert results[21008]["nominal_ms_filtered_and_old_c"][1000][1] in (49,50)
    assert results[10240]["nominal_ms_filtered_and_old_c"][1000][1]==29
    return dict(model_only=True,rank1=launches,steps=results)


def off(attached=False):
    directory=OUT/("attached_20261216_172019_618717" if attached else "off_20261216_171813_568994")
    assert sha(directory/"image.bin")=="e8bafd253174511eb3f5ccbd206dc6a26fb816f22fa610b97fef5ffa046f76f2"
    for name in ("before","after"):
        s=json.loads((directory/(name+".json")).read_bytes())
        assert s["mc_fw_build"]==2026121608 and s["pwm"]==0 and s["state"]=="SAFE" and s["bp_vdc"]<2
    d=json.loads((directory/"readings.json").read_bytes())
    x,y=np.array(d["samples"]).T
    assert len(x)==512 and all(h[1]==16000 for h in d["history"])
    h=d["history"][-1]
    assert h[10] and not h[16]
    def pair(value):
        return np.array([(value&65535)//16,value>>20])
    change=pair(h[8])-pair(h[7])
    levels=list(d["aux"])
    if not attached:
        levels=json.loads((OUT/"off_20261216_171743_090385/readings.json").read_bytes())+levels
    for row in levels:
        assert row["pc2_mode"]==3 and row["pc2_pull"]==0 and int(row["sqr1"],16)&15==0
    return dict(**stats(x,y),median_adc=[float(np.median(x)),float(np.median(y))],
                start_tick=d["aux"][0]["tick"], end_tick=d["aux"][-1]["tick"],
                pc2_volts_at_3V3=[r["temp"]*3.3/65536 for r in d["aux"]],
                data_sha256=sha(directory/"readings.json"),
                max_sum_step_record_delta_adc=change.tolist(),comparisons=h[2],
                peak_sd_high=h[14],peak_bif=h[15],pc2_d=[r["temp"] for r in levels],
                adc1_rank1=[int(r["sqr1"],16)>>6&31 for r in levels])


def log_summary():
    path=OUT/"stats.csv"
    with path.open(encoding="utf-8") as f:
        rows=list(csv.DictReader(f))
    dec16=[r for r in rows if r["time"].startswith("2026-12-16") and float(r["vdc"])>290]
    marker=["2026-12-12 15:07:38","2026-12-12 15:07:44","2026-12-13 19:17:27",
            "2026-12-13 19:25:24","2026-12-13 19:28:15","2026-12-16 11:36:28"]
    events=[r for r in rows if r["time"] in marker]
    assert [r["time"] for r in events]==marker
    evidence={}
    for pattern in ("j1_status_*","driver_power_status_*"):
        p,=(AR/"air56_break_dma_entry").glob(pattern)
        data=json.loads(p.read_bytes())
        assert all(r["mc_fw_build"]==2026121222 and r["pwm"]==0 for r in data)
        evidence[p.name]=[r["bp_vdc"] for r in data]
    return dict(rows=len(rows),sha256=sha(path),events_utc=events,pair_evidence=evidence,
                dec16_above_290=Counter(r["old_temp_c"] for r in dec16))


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    sources=json.loads((AR/"air56_feedback_review/comparison.json").read_bytes())
    proof=dict(log=log_summary(),off=off(),attached=off(True),simulation=step_test(),
               runs={},physical_cause_proven=False)
    assert proof["attached"]["start_tick"]>proof["off"]["end_tick"]
    assert proof["attached"]["comparisons"]>proof["off"]["comparisons"]
    for record in sources["records"]:
        key=record["native"]
        if key in (1604,1606) or "5hz" in record["run"]:
            p,=AR.glob("air56*/"+record["run"]+"/*/capture_pages.zip")
            proof["runs"][key]=analyze(p,record)
    assert set(proof["runs"])=={1204,1208,1604,1606}
    (OUT/"audit.json").write_text(json.dumps(proof,indent=2),encoding="utf-8")
    print(proof["off"])
    print(proof["attached"])
    for k,r in proof["runs"].items():
        print(k,r.get("fit"),r["pairs"]["VW"])


if __name__=="__main__":
    main()
