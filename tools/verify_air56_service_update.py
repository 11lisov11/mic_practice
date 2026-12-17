"""Rehearse web deployment entirely on disk with fake process and HTTP interfaces."""
import base64
import hashlib
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

import air56_hmi_transaction as ui
import air56_service_web as service
from prepare_air56_calibration_hmi import BASE, ORIGINAL, OUT, PAIR, digest


def verify(*, ui=ui, service=service, candidate=OUT, pair=PAIR, previous=None, prior=None,
           target_fixture=None):
    script = service.script()
    compile(script, "deploy.py", "exec")
    new = ui.snapshot(candidate/"web_hmi")
    old = ui.snapshot((previous or BASE.parent/"air56_operator_hmi_v2")/"web_hmi")
    ui.require(ui.hashes(old)==ui.APPROVED, "Operator release")
    fixture = prior or OUT/"usb_prior.json"
    ui.idle(json.loads(fixture.read_bytes()))
    cases = ("install", "wrong_js", "wrong_peer", "wrong_reference", "armed", "stale")
    if target_fixture is not None:
        cases += ("timing_failure",)
    for case in cases:
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)/"web_hmi"
            (root/"static").mkdir(parents=True)
            for k,v in old.items():
                (root/k).write_bytes(v)
            cal = Path(work)/"cal.json"
            cal.write_bytes(ORIGINAL.read_bytes() + (b" " if case=="wrong_reference" else b""))
            before = cal.read_bytes()
            status = dict(json.loads((target_fixture or fixture).read_bytes()), fw_build=pair[0],bp_fw_build=pair[1],
                          mc_fw_build=pair[1], hmi_vbus_hv_calibrated=0,
                          hmi_vbus_reference_accepted=1,air56_operator_schema=1,air56_duration_s=None)
            if case=="wrong_peer":
                status["mc_fw_build"]=2026121502
            cfg = dict(root=str(root),cal=str(cal),candidate=str(candidate/"web_hmi/server.py"),
                static_files={k:base64.b64encode(v).decode() for k,v in new.items() if k!="server.py"},
                new_hashes=ui.hashes(new),cal_sha=digest(ORIGINAL),prospective_identity=status)
            def get(path):
                if path=="api/status":
                    actual = dict(status)
                    if case=="armed":
                        actual["hmi_hv_armed"]=1
                    if case=="stale":
                        actual["bp_vbus_age_ms"]=300
                    if case=="timing_failure":
                        actual.update(foc_experiment_flags=0, foc_timing_fault=1,
                                      foc_timing_ready=False, algorithm_fast_cycles=4014)
                    return json.dumps(dict(ok=True,data=actual)).encode()
                if path=="app.js" and case=="wrong_js":
                    return old["static/app.js"]
                return (root/"static"/(path or "index.html")).read_bytes()
            with (patch.object(ui,"ROOT",root),patch.object(ui,"CAL",cal),patch.object(ui,"current"),
                  patch.object(ui,"get",get),patch("time.sleep"),patch("os.kill") as kill,
                  patch.object(ui,"service_pid",side_effect=lambda: 90000+kill.call_count)):
                try:
                    service.require_service_check(service.deploy_service(cfg,"check",ui))
                    result=service.deploy_service(cfg,"apply",ui)
                except RuntimeError as err:
                    if case=="install":
                        raise
                    rollback = case in ("wrong_js","armed","stale","timing_failure")
                    ui.require(("Prior files restored" in str(err))==rollback and
                               kill.call_count==(2 if rollback else 0),case)
                    ui.require(ui.snapshot(root)==old, "Old web readback")
                else:
                    ui.require(case=="install" and kill.call_count==1 and result["deployed"], case)
                    ui.require(ui.snapshot(root)==new and ui.snapshot(Path(result["backup"]))==old,"Backup")
            ui.require(cal.read_bytes()==before and list(root.parent.glob("cal.json.*"))==[], "Calibration")
    return dict(cases=list(cases),deployment_sha256=hashlib.sha256(script.encode()).hexdigest())


if __name__=="__main__":
    print(json.dumps(verify()))
