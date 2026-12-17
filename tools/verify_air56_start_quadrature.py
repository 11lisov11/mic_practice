"""Read the saved pages and run the old and candidate ARM binaries on the PC."""
import json
import math
from concurrent.futures import ProcessPoolExecutor, as_completed

import verify_air56_bootstrap as boot
import verify_air56_lso_adc_window as adc
from prepare_air56_start_quadrature import BASE, CAP, NEW, OUT, ROOT, digest, prev
from read_air56_lso_capture import (AMP, HEADER, ROW, decode, decode_start, decode_start_q,
    decode_start_common_mode, decode_start_balance, page_data)
from verify_air56_adc_zero import polarize
from verify_air56_lso_step_window import page
from verify_air56_lso_timing_aspep import Firmware, test_ccm_startup

ELF_NAME = prev.release.NAME + ".elf"


def archive():
    raw=(CAP/"capture.bin").read_bytes()
    report, rows=decode(raw)
    ep,header=page_data((CAP/"page_000.bin").read_bytes(),0)
    def read(index):
        return page_data((CAP/f"page_{index:03}.bin").read_bytes(),index,ep)[1]
    assert raw==header+b''.join(read(i) for i in range(1,(len(rows)+1)//2+1))[:len(rows)*ROW.size]
    _,start,end,_,reason,_,fault,_=HEADER.unpack(header)
    diag=decode_start(read(259)+read(260),start,end,reason)
    magnet=diag['magnetization']
    peak=decode_start_q(read(262),start,magnet['checks'])
    assert fault==16 and not diag['entered_run'] and peak['vq_at_peak_command_counts']==0
    return dict(summary=report, magnetization=magnet, iq_peak=peak, common_mode=decode_start_common_mode(read(272),start))


def model(case, legacy=False):
    stage=BASE if legacy else OUT
    adc.startup.NEW=prev.NEW if legacy else NEW
    elf=stage/"image"/ELF_NAME
    diag={}
    # One measured stationary input direction cannot identify the q column of
    # the plant. Use the same weak +d column for two different q responses.
    # These are effective stationary-axis gains, not fitted IPM delays.
    def poles(duties, currents, bus):
        u,v,w=[bus*t/adc.TIMER_HALF for t in duties]
        if min(duties)==0 and max(duties)<=adc.TIMER_HALF//4:
            a,b=(2*u-v-w)/3,(v-w)/math.sqrt(3)
            sign=-1 if case=="negative" else 1
            cross=0 if case=="weak_independent" else .65*sign
            # Scale the d column to the last uncompensated 2344 mean.
            # The orthogonal column is unmeasured and is varied independently.
            alpha,beta=a-.188*sign*b,.092*b+cross*a
            return alpha,(-alpha+math.sqrt(3)*beta)/2,(-alpha-math.sqrt(3)*beta)/2
        res=[]
        for x,i in zip((u,v,w),currents):
            sign=max(-1.,min(1.,i/.012))
            res.append(max(0.,min(bus,x-bus*.016*2.7*sign))-.75*sign)
        return res
    track=[]
    def observe(link,ms):
        if link.fw.get(link.mc+25,'B')!=4: return
        foc=link.s['FOCVars']
        if link.fw.get(link.s['air56_start_clamp_eighths'],'B')==8:
            pair=link.s['air56_pair_diag']
            # q and d for the latest complete period are collected in native
            # diagnostics; medium-rate samples here show the actual applied Vq.
            track.append([ms,link.fw.get(foc+18,'h'),link.fw.get(foc+20,'h'),
                          link.fw.get(pair+26,'h')*AMP])
    def frozen(link):
        st=link.fw.get(link.trace+12)
        diag["common"]=decode_start_common_mode(page(link,272,st),st)
        if not legacy:
            diag["balance"]=decode_start_balance(page(link,273,st),st)
        raw=page(link,259,st)+page(link,260,st)
        header=HEADER.unpack(page(link,0,st))
        diag["motor"]=decode_start(raw,st,header[2],header[4])
    args={}
    if case=="archive":
        _,rows=decode((CAP/"capture.bin").read_bytes())
        # Only the last sample of each group was frozen. Hold each 10-ms row
        # as a negative control; the 3584 individual JDRs cannot be replayed.
        vectors=[(a*AMP,b*AMP,(-a-b)*AMP) for _,a,b,*_ in rows]
        args["sample_currents"]=lambda t:vectors[min((t-1)//160,len(vectors)-1)]
    if case=="zero":args["sample_currents"]=lambda t:(0.,0.,0.)
    if case=="pair_disagree":
        def disagree(tick):
            u=.18 if tick%2 else -.18
            v=(-u-math.sqrt(3)*.09)/2
            return u,v,-u-v
        args["sample_currents"]=disagree
    if case=="stall":args["rotor_locked"]=True
    result=adc.model_from_timer(elf,stage,320.,duration_ms=5000,expect_run=None,expected_fault=None,
        prepare_feedback=polarize,use_adc_irq=True,caps=3,settled_from_s=3,report_speed_deviation=True,
        observe_command=observe,output=frozen,startup_limit_V=34.,inverter_poles=None if case=="ideal" else poles, **args)
    if not legacy:
        b=diag["balance"]
        assert b["last_probe_vq_counts"]**2+b["last_probe_vd_counts"]**2<=2918**2
    result.update(diagnostics=diag,full_clamp_trace=track)
    m=diag["motor"]["magnetization"]
    print(case,legacy,result['first_run_ms'],result['first_fault'],result['stop_ms'],
          round(m['last_iq_counts']*AMP,3), round(m['id_counts']['last']*AMP,3),diag.get("balance"),flush=True)
    return result


if __name__=="__main__":
    evidence=archive()
    models={}
    with ProcessPoolExecutor(max_workers=8) as pool:
        jobs={pool.submit(model,case,legacy):(case+"_2344" if legacy else case)
              for case in ("coupled","weak_independent","negative","ideal","archive","zero","pair_disagree","stall")
              for legacy in ((True,False) if case in ("coupled","weak_independent") else (False,))}
        for job in as_completed(jobs): models[jobs[job]]=job.result()
    elf=OUT/"image"/ELF_NAME
    ccm=test_ccm_startup(elf)
    counts,_=Firmware(elf).off_dwt_fixture()
    assert len(counts)==64 and max(counts)<4000
    boot.NEW=NEW
    event,before,zeros=boot.evidence()
    for bootstrap in (True,False):
        assert list(boot.replay(elf,zeros,event,before,bootstrap))==list(event["phase_counts"])
    hashes=json.loads((OUT/"preserved_inputs_sha256.json").read_text())
    assert all(digest(ROOT/file)==h for file,h in hashes.items())
    for name in ("drive_parameters.h","air56_st_lso_limits.h","air56_lso_field_guard.h","air56_start_pairs.h"):
        assert digest(OUT/"Inc"/name)==digest(BASE/"Inc"/name)
    report=dict(recorded=evidence,models=models,ccm_bytes=ccm,emu_cases=len(counts),
                emu_max_instructions=max(counts),raw_trip_replayed=True,archived_files=len(hashes),
                binary_sha256=digest(elf.with_suffix(".bin")),real_dwt_test=False,hardware_commands=0)
    for key in ("ideal", "coupled", "negative"):
        run = models[key]
        low, high = run["settled_rpm_range"]
        assert run["first_fault"] == 0 and run["stop_ms"] == 5000
        assert 285 <= low <= high <= 315 and run["speed_band_pass"]
    for key, run in models.items():
        if key.endswith("_2344"):
            continue
        for _, vq, vd, _ in run["full_clamp_trace"]:
            assert abs(vq) <= 2918 // 4 and vd * vd + vq * vq <= 2918 ** 2
    for k in ("archive","zero","pair_disagree","weak_independent","coupled_2344"):
        assert models[k]["first_fault"]==16 and models[k]["first_run_ms"] is None
    disagreement=models["pair_disagree"]["diagnostics"]["balance"]
    assert disagreement["opposite_sign_windows"] and not disagreement["correction_commands"]
    old=models["weak_independent_2344"]["diagnostics"]["motor"]["magnetization"]
    actual=evidence["magnetization"]
    assert abs(old["id_counts"]["last"]-actual["id_counts"]["last"])*AMP < .02
    assert abs(old["last_iq_counts"]-actual["last_iq_counts"])*AMP < .02
    new=models["weak_independent"]["diagnostics"]["motor"]["magnetization"]
    assert 0 < new["last_iq_counts"] < .6*old["last_iq_counts"]
    assert models["stall"]["first_fault"] and models["stall"]["stop_ms"]<5000
    uno_manifest = json.loads((OUT/"build/uno/unoq_mcsdk_scalar.build-manifest.json").read_text())
    assert uno_manifest["firmware_build_id"] == NEW[0]
    uno_hash = next(row["sha256"] for row in uno_manifest["artifacts"]
                    if row["file"] == uno_manifest["flash_artifact"])
    assert digest(OUT/"image/UNOQ-LSO_CAPTURE.elf-zsk.bin") == uno_hash.lower()
    report.update(uno_sha256=uno_hash.lower(), builds=NEW, checks_passed=True)
    (OUT/"verification.json").write_text(json.dumps(report,indent=2))
