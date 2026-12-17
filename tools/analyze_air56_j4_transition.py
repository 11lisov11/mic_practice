"""Offline analysis for the paired 16 December OFF-only 1608 records."""
from pathlib import Path
import json
import hashlib
import csv
from datetime import datetime
import numpy as np

ROOT = Path(__file__).resolve().parents[1]/"artifacts/air56_tso_current_review"
PRE = ROOT/"j4_transition_20261216_1728"
RUN = ROOT/"j4_on_20261216_1842"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(d):
    assert sha(d/"image.bin") == "e8bafd253174511eb3f5ccbd206dc6a26fb816f22fa610b97fef5ffa046f76f2"
    data = [json.loads(x) for x in (d/"readings.jsonl").read_text(encoding="utf-8").splitlines()]
    for i,r in enumerate(data):
        h=r["hmi"]
        assert "error" not in r and r["n"]==i and len(r["vw"])==64
        assert h["fw_build"]==2026121607 and h["mc_fw_build"]==2026121608
        assert h["pwm"]==h["run_id"]==h["hmi_hv_armed"]==h["hmi_hv_started"]==0 and h["state"]=="SAFE"
        assert r["bdtr"] & 0x8000 == 0 and r["history"][1]==16000
        assert max(h[k] for k in ("mc_age_ms","bp_vbus_age_ms","bp_temp_age_ms"))<300
        assert not i or (r["tick"]>data[i-1]["tick"] and r["history"][2]>data[i-1]["history"][2])
    return data


def metric(values):
    return dict(mean=float(np.mean(values)),median=float(np.median(values)),std=float(np.std(values)),
                limits=[float(min(values)),float(max(values))])


def summary(rows):
    v,w=np.vstack([r["vw"] for r in rows]).T
    pc2=np.array([r["pc2"] for r in rows])
    return dict(begin=rows[0]["local"],end=rows[-1]["end"],packets=len(rows),pairs=len(v),
                pc2_filtered=metric(pc2),pc2_estimated_V=metric(pc2*3.3/65536),
                bus_V=metric([r["hmi"]["bp_vdc"] for r in rows]),
                old_scale_C=sorted({r["hmi"]["bp_temp_c"] for r in rows}),
                V_adc=metric(v),W_adc=metric(w),difference_adc=metric(v-w),
                corr=float(np.corrcoef(v,w)[0,1]))


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    prev,run=read(PRE),read(RUN)
    assert len(run)>=84 and run[0]["tick"]<prev[-1]["tick"]
    # Confirmed on at the beginning. Keep the entire first window before
    # the operator was asked to switch off. Skip the transition and settling.
    on,off=run[:20],run[64:84]
    assert all(r["hmi"]["bp_vdc"]==9 for r in on)
    assert all(r["hmi"]["bp_vdc"]<9 for r in off)
    assert off[0]["local"]>"2026-12-16T18:43:28"
    assert all(r["history"][5:7]==run[0]["history"][5:7] for r in run[:84])
    proof=dict(flash_sha256=sha(RUN/"image.bin"),source_sha256=sha(RUN/"readings.jsonl"),
               baseline_sha256=sha(PRE/"readings.jsonl"),previous_boot_off=summary(prev),
               first_on=summary(on),after_off=summary(off),last_window=summary(run[-20:]),
               switch_on_captured=False,raw_ipm_tso_measured=False,
               paired_counts=len(run),first_tick=run[0]["tick"],last_tick=run[-1]["tick"],
               SD=sorted({r["hmi"]["mc_sd_live"]["level"] for r in run}),
               active_masks=sorted({r["hmi"]["mc_fault_current_mask"] for r in run}),
               history_masks=sorted({r["hmi"]["mc_fault_occurred_mask"] for r in run}),
               max_step_changes=[],bus_steps=[])
    for i,r in enumerate(run):
        if not i or run[i-1]["hmi"]["bp_vdc"]!=r["hmi"]["bp_vdc"]:
            proof["bus_steps"].append([i,r["local"],r["hmi"]["bp_vdc"]])
        if i and r["history"][5:7]!=run[i-1]["history"][5:7]:
            proof["max_step_changes"].append([i,r["local"],r["history"][5:7]])
    with (RUN/"series.csv").open("w",encoding="utf-8",newline="") as stream:
        writer=csv.writer(stream)
        writer.writerow(["index","MSK","window","tick_ms","bus_V","PC2_filtered","PC2_est_V","old_C",
                         "V_med","W_med","V_std","W_std","diff_std","SD","fault"])
        for i,r in enumerate(run):
            v,w=np.asarray(r["vw"]).T
            h=r["hmi"]
            tag="J4_on" if i<20 else "J4_off" if 64<=i<84 else ""
            writer.writerow([i,r["local"],tag,r["tick"],h["bp_vdc"],r["pc2"],r["pc2"]*3.3/65536,
                             h["bp_temp_c"],np.median(v),np.median(w),v.std(),w.std(),(v-w).std(),
                             h["mc_sd_live"]["level"],h["mc_fault_current_mask"]])
    (RUN/"comparison.json").write_text(json.dumps(proof,indent=2),encoding="utf-8")
    print(proof["bus_steps"],proof["max_step_changes"])
    for k in ("first_on","after_off","last_window"):
        print(k,proof[k])


if __name__=="__main__":
    main()
