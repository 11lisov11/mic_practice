"""Rehearse web updates against temporary copies and localhost with simulated RPC."""
import json
import tempfile
import threading
from pathlib import Path
from urllib.request import build_opener, ProxyHandler

import air56_hmi_transaction as ui
from air56_release_guard import check_report, require_web_preflight
from local_stop_hmi_selftest import Rpc, Logs
from prepare_air56_timing_pair import OUT, UI, PAIR, RELEASE
from web_hmi_command_guard_selftest import load_server_module


def served(root, expected, pair):
    module = load_server_module(root.parent)
    rpc = Rpc(module)
    sample = json.loads((RELEASE/"passive_status_20261215_195515/status0.json").read_bytes())
    rpc.data = dict(sample, fw_build=pair[0], mc_fw_build=pair[1], bp_fw_build=pair[1],
                    state="SAFE", run_id=0, pwm=0, bp_vdc=0, vdc=0, bp_vbus_raw=0,
                    mc_status=9, bp_status=9, bp_fault=5, mc_fault=5, mc_fault_reason=8,
                    mc_fault_current_mask=4, mc_fault_occurred_mask=4, mc_fault_motor_state=10)
    server = module.ThreadingHTTPServer(("127.0.0.1",0),module.Handler)
    server.app = module.AppState(rpc,Logs(),status_log_interval=0)
    thread = threading.Thread(target=server.serve_forever,args=(.05,),daemon=True)
    thread.start()
    opener = build_opener(ProxyHandler({}))
    try:
        def get(name):
            with opener.open(f"http://127.0.0.1:{server.server_port}/{name}",timeout=3) as reply:
                assert reply.status == 200 and reply.headers["Cache-Control"] == "no-store"
                return reply.read()
        for name in ("index.html","style.css","app.js"):
            assert get("" if name=="index.html" else name) == expected["static/"+name]
        data = json.loads(get("api/status"))["data"]
        assert (data["fw_build"],data["mc_fw_build"]) == pair
        assert data["air56_duration_s"] is None and data["air56_clear_available"] is False
        assert data["mc_fault_current_mask"] == 4 and data["pwm"] == data["run_id"] == 0
        assert not rpc.commands and rpc.reads == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def rehearsal():
    if not __debug__:
        raise RuntimeError("Enable validation assertions")
    proof = json.loads((OUT/"pc_verification.json").read_bytes())
    check_report(proof, PAIR, OUT)
    before, after = ui.snapshot(UI/"web_hmi"), ui.snapshot(OUT/"web_hmi")
    assert ui.hashes(before) == ui.APPROVED
    current = (2026121503,2026121502)
    results = {}
    for mode in ("invalid_calibration","stale_js","restart_failure","success"):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)/"web_hmi"
            (root/"static").mkdir(parents=True)
            for name in ui.FILES:
                (root/name).write_bytes(before[name])
            restarts = []
            def guard():
                # All identities and preflight outcomes here are simulated.
                require_web_preflight(dict(server_verified=True,
                                           calibration_valid_for_pair=mode!="invalid_calibration"))
            def restart():
                restarts.append(True)
                if mode=="restart_failure" and len(restarts)==1:
                    raise OSError("simulated failure")
            def verify():
                if mode=="stale_js":
                    (root/"static/app.js").write_bytes(before["static/app.js"])
                served(root,after,PAIR)
            try:
                ui.transaction(root,after,ui.APPROVED,guard,restart,verify)
                assert mode == "success"
            except RuntimeError as err:
                if mode=="invalid_calibration":
                    assert "calibration mismatch" in str(err) and not (root/"backups").exists()
                elif mode=="stale_js":
                    assert isinstance(err.__cause__,AssertionError)
                elif mode=="restart_failure":
                    assert isinstance(err.__cause__,OSError)
                else:
                    raise
            expected = after if mode=="success" else before
            assert ui.snapshot(root)==expected
            if mode!="invalid_calibration":
                backup, = (root/"backups").iterdir()
                assert ui.snapshot(backup)==before
            if mode!="success":
                served(root,before,current)
            assert len(restarts)=={"success":1,"invalid_calibration":0}.get(mode,2)
            results[mode]=dict(restarts=len(restarts),final_hashes=ui.hashes(expected))
    return dict(localhost_only=True,hardware_commands=0,simulated_preflight=True,results=results)


if __name__=="__main__":
    print(json.dumps(rehearsal(),indent=2))
