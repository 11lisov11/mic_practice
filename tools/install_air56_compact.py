"""Static-only update of a staged 1603/1604 panel. No MCU, service or output commands."""
import argparse
from contextlib import nullcontext
import datetime
import json
from pathlib import Path
import subprocess

from air56_cold_dwt_service import script
from prepare_air56_vf_shadow import once
from stage_air56_compact import OUT, ROOT, ssh_base, ui, verify


def source():
    # Reuse the OFF checks for the calibrated pair. No firmware transaction is run.
    bundle = script()
    check = bundle[bundle.index("def idle(d):"):bundle.index("def hashes(files):")]
    check = once(check, "fw_build=2026121601, mc_fw_build=2026121602, bp_fw_build=2026121602",
                        "fw_build=2026121603, mc_fw_build=2026121604, bp_fw_build=2026121604")
    check = once(check, "hmi_vbus_hv_calibrated=0, hmi_vbus_reference_accepted=1",
                        "hmi_vbus_hv_calibrated=1, hmi_vbus_reference_accepted=1, hmi_hv_enabled=1")
    library = Path(ui.__file__).read_text(encoding="utf-8")
    return (library[:library.index("def idle(d):")] + check +
            library[library.index("def hashes(files):"):library.index("def transaction(")] +
            library[library.index("def service_pid():"):library.index("def current():")] + UPDATE)


UPDATE = r'''
def apply_panel(config, apply):
    folder = Path(config["folder"])
    require(folder.parent == Path.home() == Path("/home/arduino") and
            folder.name.startswith(".air56-panel-") and folder.resolve() == folder, "Stage path")
    pid = service_pid()
    manifest = json.loads((folder/"manifest.json").read_bytes())
    require(manifest == dict(before=config["original_sha256"],after=config["candidate_sha256"],
                            active=False), "Unexpected candidate")
    old = snapshot(folder/"original")
    require(hashes(old)==manifest["before"] and old==snapshot(ROOT), "Installed panel or backup changed")
    new = old.copy()
    order = ("static/style.css","static/app.js","static/index.html")
    for name in order:
        path = folder/"candidate"/name
        require(path.resolve()==path, name)
        new[name] = path.read_bytes()
    require(hashes(new)==manifest["after"], "Candidate changed")
    sidecar = Path(str(CAL)+".1603-1604.json")
    calibration = CAL.read_bytes(),sidecar.read_bytes()

    def guard():
        require(pid==service_pid() and calibration==(CAL.read_bytes(),sidecar.read_bytes()),
                "Server process or calibration changed")
        reply = json.loads(get("api/status"))
        require(reply.get("ok") is True, "HMI status")
        d = idle(reply["data"])
        require(d.get("air56_operator_schema")==1 and d.get("air56_duration_s") is None
                and d.get("mc_vdc")==d["bp_vdc"] and not d.get("air56_clear_available"),
                "Unexpected operator status")
        return {k:d[k] for k in ("ts","bp_seq","bp_vdc","pwm","run_id","hmi_hv_armed",
                                 "mc_fault_current_mask","mc_age_ms","hmi_vbus_hv_calibrated")}

    def check_served(files):
        for name in order:
            uri = "" if name.endswith("/index.html") else name.split("/")[1]
            require(get(uri)==files[name], "HTTP readback " + name)

    first = guard()
    check_served(old)
    time.sleep(.2)
    second = guard()
    require(second["ts"]>first["ts"] and first["bp_seq"]!=second["bp_seq"], "Stale OFF frame")
    require(snapshot(ROOT)==old, "Live files changed")
    if apply:
        changed = []
        try:
            for name in order:
                replace_file(ROOT/name,new[name])
                changed.append(name)
            require(snapshot(ROOT)==new,"Readback from disk")
            check_served(new)
            final = guard()
        except BaseException:
            for name in reversed(changed):
                replace_file(ROOT/name,old[name])
            require(snapshot(ROOT)==old,"Rollback failed")
            check_served(old)
            raise
    else:
        final = second
    return dict(installed=apply,first=first,second=second,final=final,backup=str(folder/"original"),
                service_pid=pid,calibration_unchanged=True,server_unchanged=True,actuation_commands=0,
                http_verified=True,hashes=hashes(new if apply else old))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt",type=Path)
    parser.add_argument("--apply-j1-and-15v-off",action="store_true")
    parser.add_argument("--usb",action="store_true",help="Use the verified Uno Q USB tunnel")
    args = parser.parse_args()
    report = json.loads(args.receipt.read_bytes())
    checked = verify()
    ui.require(report["candidate_verified"] and report["backup_verified"] and
               report["original_sha256"]==checked["before"] and
               report["candidate_sha256"]==checked["after"],"Staged bundle mismatch")
    params = {name:report[name] for name in ("folder","original_sha256","candidate_sha256")}
    body = source() + "\nprint(json.dumps(apply_panel(" + json.dumps(params) + ", " + repr(args.apply_j1_and_15v_off) + ")))\n"
    ssh = ssh_base("192.168.1.138",2222,"arduino",ROOT/".unoq_ssh/id_ed25519",
                   ROOT/".unoq_ssh/known_hosts")
    tunnel = nullcontext()
    if args.usb:
        from install_air56_cold_dwt import board_ports, tunnels
        board_ports()
        tunnel = tunnels()
        ssh = ssh_base("127.0.0.1",12222,"arduino",ROOT/".unoq_ssh/id_ed25519",
                       ROOT/".unoq_ssh/known_hosts")
        ssh[1:1] = ["-o","HostKeyAlias=[192.168.1.138]:2222"]
    with tunnel:
        result = json.loads(subprocess.check_output(ssh+["python3 -B -"],input=body.encode(),timeout=35))
    result["transport"] = "USB" if args.usb else "Wi-Fi"
    path = OUT / datetime.datetime.now().strftime("web_update_%Y%m%d_%H%M%S.json")
    with path.open("x", encoding="utf-8") as f:
        json.dump(result,f,indent=2)
    print(path, result["installed"], result["final"])


if __name__=="__main__":
    main()
