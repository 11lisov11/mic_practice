"""Prepare a private inactive copy on the Uno Q Linux host. No restart or controller commands."""
import base64
import datetime
import json
from pathlib import Path
import subprocess
import tempfile

import air56_hmi_transaction as ui
from prepare_air56_compact import OUT, prepare
from prepare_air56_start_notice import BASE, ROOT
from unoq_wifi_hmi_deploy import ssh_base

REMOTE_STAGE = r'''
def inspect_panel():
    reply = json.loads(get("api/status"))
    require(reply.get("ok") is True, "HMI status")
    d = reply["data"]
    for k,v in dict(fw_build=2026121603,mc_fw_build=2026121604,bp_fw_build=2026121604,
                    air56_operator_schema=1,state="SAFE",pwm=0,hmi_hv_armed=0,
                    hmi_hv_started=0,mc_transport_fault=0,hmi_hv_enabled=1,
                    bp_vbus_valid=1).items():
        require(type(d.get(k)) is type(v) and d[k]==v, k)
    for k in ("mc_age_ms","bp_vbus_age_ms","bp_temp_age_ms"):
        require(type(d.get(k)) is int and 0 <= d[k] < 300,k)
    return {k:d.get(k) for k in ("ts","fw_build","mc_fw_build","run_id","state","pwm",
              "hmi_hv_armed","hmi_hv_started","bp_vdc","mc_fault","mc_fault_current_mask")}

def stage(config):
    import base64
    directory = Path.home()
    require(directory == Path("/home/arduino") and directory.resolve() == directory, "SSH identity")
    pid = service_pid()
    original = snapshot(ROOT)
    require(hashes(original) == config["before"], "Live web files changed")
    before = inspect_panel()
    calibration = CAL.read_bytes()
    candidate = {k:base64.b64decode(v,validate=True) for k,v in config["payload"].items()}
    require(set(candidate)==set(FILES)-{"server.py"}, "Only static files allowed")
    require(hashes(dict(original,**candidate)) == config["after"], "Source checksum")
    folder = Path(tempfile.mkdtemp(prefix=".air56-panel-",dir=directory))
    for label,files in (("original",original),("candidate",candidate)):
        (folder/label/"static").mkdir(mode=0o700,parents=True)
        for key,data in files.items():
            dest=folder/label/key
            with dest.open("xb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            require(dest.read_bytes()==data, "Readback: "+key)
    manifest = {"before":config["before"],"after":config["after"],"active":False}
    with (folder/"manifest.json").open("x") as f:
        json.dump(manifest,f,indent=2)
    require(json.loads((folder/"manifest.json").read_bytes()) == manifest, "Manifest")
    after = inspect_panel()
    require(after["run_id"] == before["run_id"] and service_pid()==pid and
            snapshot(ROOT)==original and CAL.read_bytes()==calibration, "Live state changed")
    return dict(folder=str(folder),candidate_verified=True,backup_verified=True,
                live_files_unchanged=True,reference_unchanged=True,service_pid=pid,
                before=before,after=after,installed=False,commands_sent=0)
'''


def verify():
    with tempfile.TemporaryDirectory() as work:
        candidate = prepare(Path(work))
    files = ui.snapshot(OUT/"web_hmi")
    ui.require(ui.hashes(files)==candidate,"Unreproducible compact UI")
    baseline = ui.hashes(ui.snapshot(BASE/"web_hmi"))
    ui.require(baseline["server.py"] == candidate["server.py"],"Server changed")
    script = OUT/"web_hmi/static/app.js"
    fixture = ROOT/"artifacts/air56_idle_watch_1604/select_vf_off_20261216_135028_376689/after2.json"
    subprocess.run(["node","--check",script],check=True)
    subprocess.run(["node",ROOT/"tests/air56_operator_ui.cjs",script,fixture,
                    "--start-notice","--compact"],check=True)
    return dict(before=baseline,after=candidate,
                payload={k:base64.b64encode(v).decode("ascii") for k,v in files.items()
                         if k.startswith("static/")})


def main():
    config = verify()
    ssh = ssh_base("192.168.1.138",2222,"arduino",ROOT/".unoq_ssh/id_ed25519",
                   ROOT/".unoq_ssh/known_hosts")
    body = Path(ui.__file__).read_bytes() + b"\n" + REMOTE_STAGE.encode()
    body += b"\nprint(json.dumps(stage(" + json.dumps(config).encode("ascii") + b")))\n"
    report = json.loads(subprocess.check_output(ssh+["python3 -B -"],input=body,timeout=30))
    report.update(original_sha256=config["before"],candidate_sha256=config["after"])
    path = OUT / datetime.datetime.now().strftime("stage_%Y%m%d_%H%M%S.json")
    with path.open("x",encoding="utf-8") as f:
        json.dump(report,f,indent=2)
    print(path)
    print(report["folder"],report["after"])


if __name__ == "__main__":
    main()
