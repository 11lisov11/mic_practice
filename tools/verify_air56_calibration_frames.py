"""Compare the released web files and the offline candidate. No board connections."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from prepare_air56_calibration_frames import BASE, OUT, ROOT, prepare, once
from prepare_air56_calibration_hmi import ORIGINAL, PAIR, digest
from verify_air56_calibration_hmi import http_trial, load_server_module


def exercise(folder, work, improved, *, simulated_pair=None):
    web = load_server_module(folder)
    source = work/("new.json" if improved else "old.json")
    shutil.copyfile(ORIGINAL,source)
    zero = json.loads((BASE/"hardware_install_r1/after_status.json").read_bytes())
    if simulated_pair:
        zero.update(fw_build=simulated_pair[0],bp_fw_build=simulated_pair[1],mc_fw_build=simulated_pair[1])
    fixture = BASE.parent/"air56_live_faults_release/passive_status_20261215_195515/status0.json"
    good = dict(json.loads(fixture.read_bytes()), fw_build=PAIR[0],bp_fw_build=PAIR[1],mc_fw_build=PAIR[1])
    if simulated_pair:
        good.update(fw_build=simulated_pair[0],bp_fw_build=simulated_pair[1],mc_fw_build=simulated_pair[1])
    assert web.vbus_capture_precheck(zero,0)[0] and web.vbus_capture_precheck(good,320.8)[0]
    saved = dict(zero,mc_fault_occurred_mask=0x404)
    rejected_break = not web.vbus_capture_precheck(saved,0)[0]
    assert rejected_break==improved
    store = web.VbusCalibrationStore(str(source))
    frames = [dict(good,bp_seq=i,mc_seq=i,mc_live_reply_sequence=i,
                   bp_vbus_raw=raw,mc_vbus_raw=raw) for i,raw in enumerate([3010,3410]*10)]
    assert web.vbus_capture_summary(frames,320.8)["mc_vbus_raw"]["mean"]==3210
    accepted = all(web.vbus_capture_precheck(d,320.8)[0] for d in frames)
    if accepted:
        accepted=store.record_capture(web.vbus_capture_summary(frames,320.8),frames[-1])[0]
    assert accepted!=improved
    if improved:
        assert not Path(store.path).exists()
        for change in (dict(mc_seq=-1),dict(bp_rsp_age_ms=300),dict(mc_vdc=299),
                       dict(mc_vbus_raw=3000),dict(mc_fault=2),dict(bp_temp_flags=0),
                       dict(mc_fault_mask_scope="unknown"),dict(mc_fault_current_mask=64)):
            assert not web.vbus_capture_precheck(dict(good,**change),320.8)[0],change
        http_trial(web,store,good)
    assert store.is_valid(good)
    source.write_bytes(source.read_bytes()+b" ")
    invalidated = not store.is_valid(good) and not store.accepts_reference(good)
    assert invalidated==improved and not web.VbusCalibrationStore(str(source)).is_valid(good)
    source.unlink()
    assert store.is_valid(good)!=improved
    return dict(rejects_saved_break=rejected_break, rejects_mismatched_frames=not accepted,
                detects_reference_change_live=invalidated)


def ui_case(folder, work):
    harness=(ROOT/"tests/air56_operator_ui.cjs").read_text(encoding="utf-8")
    marker='  const initial = status;'
    harness=once(harness,marker,marker+"""
  const fetchStatus=ctx.fetch;
  ctx.fetch=async (url, opts) => {
    if(url==="/api/status") return fetchStatus(url,opts);
    assert.equal(url,"/api/calibration/vbus");
    const {meter_vdc} = JSON.parse(opts.body);
    const stats={mean:321,min:321,max:321};
    return {ok:true,json:async()=>({ok:true,capture:{meter_vdc,mc_vbus_raw:stats,mc_vdc:stats}})};
  };
  const input=element("vbusMeterInput");
  for (const [value,message] of [["",/калибровка не записана/],["320,8",/Точка записана/]]) {
    input.value=value;
    await element("vbusCaptureBtn").events.click();
    assert.match(element("vbusCaptureResult").textContent,message);
  }
  ctx.fetch=fetchStatus;
""")
    (work/"test.cjs").write_text(harness,encoding="utf-8")
    fixture=BASE.parent/"air56_live_faults_release/passive_status_20261215_195515/status0.json"
    simulated=dict(json.loads(fixture.read_bytes()), fw_build=PAIR[0],bp_fw_build=PAIR[1],
                   mc_fw_build=PAIR[1], hmi_hv_enabled=1, hmi_vbus_hv_calibrated=0,
                   hmi_vbus_reference_accepted=1,
                   hmi_vbus_calibration_reason="reference verified; operating voltage check pending")
    (work/"status.json").write_text(json.dumps(simulated),encoding="utf-8")
    subprocess.run(["node",work/"test.cjs",folder/"web_hmi/static/app.js",work/"status.json"],check=True)


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    before=digest(ORIGINAL)
    with tempfile.TemporaryDirectory() as tmp:
        work=Path(tmp)
        files=prepare(work)
        old=exercise(BASE,work,False)
        new=exercise(work,work,True)
        ui_case(work,work)
    assert digest(ORIGINAL)==before and prepare()==files
    report=dict(pc_only=True,hardware_commands=0,installed=False,original_sha256=before,
                baseline=old,candidate=new,web_sha256=files)
    path=OUT/"verification.json"
    if not path.exists():
        with path.open("x") as stream:
            json.dump(report,stream,indent=2)
    assert json.loads(path.read_bytes())==report
    print(json.dumps(report))
