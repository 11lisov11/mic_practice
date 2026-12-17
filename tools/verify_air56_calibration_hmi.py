"""Reproduce the original rejection, audit ELF scaling and test only on localhost."""
import hashlib
import json
import shutil
import struct
import subprocess
import tempfile
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

from local_stop_hmi_selftest import Logs, Rpc
from prepare_air56_calibration_hmi import ROOT, ORIGINAL, OUT, BASE, PAIR, prepare, digest
from verify_air56_lso_timing_aspep import Firmware
from web_hmi_command_guard_selftest import load_server_module


def compare_voltage():
    original, = (ROOT/"firmware/ready_to_flash_sd_20261006/nucleo").glob("*.elf")
    meta = json.loads(original.with_suffix(".build-manifest.json").read_text(encoding="utf-8-sig"))
    assert meta["firmware_build_id"] == 2026100601
    assert digest(original) == next(e["sha256"].lower() for e in meta["artifacts"] if e["file"]==original.name)
    paths = [original, BASE/"image/ACIM-AIR56B2-LSO_FOC.elf"]
    results = []
    for path in paths:
        fw = Firmware(path)
        bus = fw.sym["BusVoltageSensor_M1"]
        assert fw.words(fw.sym["VbusRegConv_M1"],3) == (0x50000000,4,2)
        assert fw.get(bus+2,"H") == 416
        fw.call("RVBS_Init",bus)
        initial = fw.get(bus+6,"H")
        for _ in range(3000):
            fw.call("RVBS_CalcAvVbus",bus,0)
        assert fw.get(bus+6,"H")==0
        trace = hashlib.sha256()
        flags = hashlib.sha256()
        for sweep in (range(4096), reversed(range(4096))):
            for code in sweep:
                fault = fw.call("RVBS_CalcAvVbus",bus,code<<4)
                average = fw.get(bus+6,"H")
                volts = fw.call("VBS_GetAvBusVoltage_V",bus)
                assert volts == 416*average >> 16
                trace.update(struct.pack("<HHH",code,average,volts))
                flags.update(struct.pack("<H",fault))
        results.append(dict(elf=digest(path),initial=initial,voltage=trace.hexdigest(),
                            faults=flags.hexdigest(),samples=8192))
    assert results[0]["voltage"]==results[1]["voltage"]
    assert results[0]["initial"]!=results[1]["initial"] and results[0]["faults"]!=results[1]["faults"]
    return results


def http_trial(web, store, status):
    class Fixture(Rpc):
        fixed = True
        def get(self):
            ok, data, err = super().get()
            seq = 250 if self.fixed else (249+self.reads) % 256
            data.update(bp_seq=seq,mc_seq=seq,mc_live_reply_sequence=seq)
            return ok,data,err

    rpc = Fixture(web)
    rpc.data = status
    app = web.AppState(rpc,Logs(),status_log_interval=0,vbus_calibration=store)
    server = web.ThreadingHTTPServer(("127.0.0.1",0),web.Handler)
    server.app = app
    thread = threading.Thread(target=server.serve_forever,args=(.05,),daemon=True)
    thread.start()
    opener = build_opener(ProxyHandler({}))
    try:
        def post(meter):
            req = Request(f"http://127.0.0.1:{server.server_port}/api/calibration/vbus",
                          data=json.dumps(dict(action="capture",meter_vdc=meter)).encode(),
                          headers={"Content-Type":"application/json"})
            try:
                with opener.open(req,timeout=4) as response:
                    return response.status,json.load(response)
            except HTTPError as error:
                with error:
                    return error.code,json.load(error)
        assert app.arm_snapshot(status)["hmi_vbus_hv_calibrated"]==0
        code, result = post(320.8)
        assert code==409 and "sequence" in result["error"],result.get("error")
        rpc.fixed = False
        code, result = post(290.0)
        assert code==409 and not Path(store.path).exists(), result.get("error")
        rpc.reads = 0
        code, result = post(320.8)
        assert code==200 and result["calibration"]["valid"] and rpc.reads==20, result.get("error")
        assert app.arm_snapshot(status)["hmi_hv_armed"]==0 and not rpc.commands
        assert app.arm_snapshot(status)["hmi_vbus_hv_calibrated"]==1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def check(work):
    import verify_air56_live_faults as live
    files = prepare(work)
    web = load_server_module(work)
    old = load_server_module(BASE)
    source = work/"source.json"
    shutil.copyfile(ORIGINAL,source)
    assert digest(source)==web._AIR56_REFERENCE_SHA and not web.VBUS_HV_CALIBRATION_VALID
    store = web.VbusCalibrationStore(str(source))
    record = json.loads(source.read_bytes())
    fixture = BASE.parent/"air56_live_faults_release/passive_status_20261215_195515/status0.json"
    installed = json.loads(fixture.read_bytes())
    status = dict(installed,fw_build=PAIR[0],bp_fw_build=PAIR[1],mc_fw_build=PAIR[1])
    assert old.VbusCalibrationStore(str(source)).is_valid(installed)
    assert not old.VbusCalibrationStore(str(source)).is_valid(status)
    assert store.accepts_reference(status) and not store.is_valid(status)
    assert not store.snapshot(status)["high_captured"]
    changes = [dict(fw_build=2026121503),dict(mc_fw_build=2026121502),dict(bp_fw_build=2026121502),
               dict(rpc_schema_version=4),dict(mc_capabilities=True),dict(bp_mcsdk_telemetry=0)]
    for change in changes:
        assert not store.accepts_reference(dict(status,**change))
    for change in [dict(pwm=1),dict(bp_vbus_age_ms=300),dict(mc_fault_current_mask=64),
                   dict(state="RUN"),dict(state_code=1),dict(bp_status=3),dict(mc_transport_fault=1)]:
        assert not web.vbus_capture_precheck(dict(status,**change),320.8)[0]
    ui = work/"fixture.json"
    ui.write_text(json.dumps(dict(status,hmi_hv_enabled=1,hmi_vbus_reference_accepted=1,
        hmi_vbus_hv_calibrated=0,hmi_vbus_calibration_reason=store.snapshot(status)["reason"])))
    subprocess.run(["node",ROOT/"tests/air56_operator_ui.cjs",work/"web_hmi/static/app.js",ui],check=True)
    http_trial(web,store,status)
    saved = json.loads(Path(store.path).read_bytes())
    assert saved["points"]["zero"]==record["points"]["zero"]
    assert saved["zero_identity"]==record["identity"] and saved["points"]["high"]!=record["points"]["high"]
    reopened = web.VbusCalibrationStore(str(source))
    assert reopened.is_valid(status) and not reopened.is_valid(installed)
    for change in changes:
        assert not reopened.is_valid(dict(status,**change))
    source.write_bytes(source.read_bytes()+b" ")
    assert not web.VbusCalibrationStore(str(source)).is_valid(status)
    shutil.copyfile(ORIGINAL,source)
    reopened.reset()
    assert not reopened.is_valid(status) and digest(source)==digest(ORIGINAL)
    live.OUT,live.PAIR,live.ELF=BASE,PAIR,BASE/"image/ACIM-AIR56B2-LSO_FOC.elf"
    proof=json.loads((BASE/"pc_verification.json").read_bytes())
    packets=live.tests(work,candidate_sha256=proof["images_sha256"][live.ELF.name])
    assert packets==proof["packet_tests"]
    return dict(pair=PAIR, inputs=files, original_sha256=digest(ORIGINAL), old_rejection_reproduced=True,
                reference_accepted=True, original_unmodified=True, mixed_peers_rejected=True,
                before_working_check_hv=False, simulated_capture_on_localhost=True, hardware_commands=0,
                verified_on_hardware=False, installed=False, packet_tests=packets,
                digital_voltage_sweeps=compare_voltage())


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Enable validation assertions")
    with tempfile.TemporaryDirectory() as work:
        result=check(Path(work))
    assert result["inputs"]==prepare()
    report=OUT/"calibration_pc.json"
    if report.exists():
        assert json.loads(report.read_bytes())==json.loads(json.dumps(result))
    else:
        with report.open("x", encoding="utf-8") as file:
            json.dump(result,file,indent=2)
    print("Verified original calibration reference and separate working-point validation")
