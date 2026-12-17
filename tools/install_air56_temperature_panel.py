"""1607/1608 static files only. Explicit USB update with checks, backup and rollback."""
import argparse
import base64
import datetime
import json
from pathlib import Path
import subprocess
import tempfile

from prepare_air56_temperature import BASE, OLD, PANEL, ROOT, once, panel_only, replace_builds, ui
from stage_air56_compact import REMOTE_STAGE, ssh_base
from install_air56_compact import UPDATE
from install_air56_adc_window import board_ports, tunnels
from air56_adc_window_service import script

TEST = ROOT/"artifacts/air56_fc34_1608/20261216_164906_203025/after.json"


def verify_ui(folder, pair):
    app = folder/"web_hmi/static/app.js"
    subprocess.run(["node","--check",app],check=True)
    subprocess.run(["node",ROOT/"tests/air56_temperature_ui.cjs",app,TEST],check=True)
    # Synthetic DOM only. Use an earlier idle fixture with matching version identifiers.
    fixture = ROOT/"artifacts/air56_idle_watch_1604/select_vf_off_20261216_135028_376689/after2.json"
    with tempfile.TemporaryDirectory() as work:
        path = Path(work)/"synthetic.json"
        path.write_text(replace_builds(fixture.read_text(encoding="utf-8"),(2026121603,2026121604),pair),encoding="utf-8")
        subprocess.run(["node",ROOT/"tests/air56_operator_ui.cjs",app,path,
                        "--start-notice","--compact"],check=True)


def verify():
    ui.require(__debug__, "Assertions required")
    with tempfile.TemporaryDirectory() as work:
        expected = panel_only(Path(work))
    if not PANEL.exists():
        panel_only(PANEL)
    original = ui.hashes(ui.snapshot(BASE/"web_hmi"))
    inputs = json.loads((BASE.with_name("air56_adc_window_service")/"service_verification.json").read_bytes())["inputs"]
    ui.require(all(inputs["web_hmi/"+name]==h for name,h in original.items()), "Baseline")
    files = ui.snapshot(PANEL/"web_hmi")
    ui.require(ui.hashes(files)==expected and
               {k for k in expected if original[k]!=expected[k]}=={"static/app.js","static/index.html"},
               "Unexpected candidate")
    verify_ui(PANEL,OLD)
    return dict(before=original,after=expected,payload={k:base64.b64encode(v).decode("ascii")
                for k,v in files.items() if k.startswith("static/")})


def source():
    previous = script()
    check = previous[previous.index("def idle(d):"):previous.index("def hashes(files):")]
    check = replace_builds(check,(2026121605,2026121606),OLD)
    # On the new pair there is only a historical reference. No calibration for 1607/08.
    check = once(check, "hmi_vbus_hv_calibrated=1", "hmi_vbus_hv_calibrated=0")
    code = Path(ui.__file__).read_text(encoding="utf-8")
    stage = replace_builds(REMOTE_STAGE,(2026121603,2026121604),OLD)
    stage = once(stage, '    d = reply["data"]', '    d = idle(reply["data"])')
    update = once(UPDATE, '".1603-1604.json"', '".1605-1606.json"')
    update = once(update, '    def guard():', '''    def guard():
        require(not os.path.lexists(str(CAL)+".1607-1608.json"), "Unexpected calibration file")''')
    update = once(update, 'order = ("static/style.css","static/app.js","static/index.html")',
                  'order = ("static/app.js","static/index.html")')
    return (code[:code.index("def idle(d):")] + check +
            code[code.index("def hashes(files):"):code.index("def transaction(")] +
            code[code.index("def service_pid():"):code.index("def current():")] + stage + update)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply-panel-usb",action="store_true")
    args = parser.parse_args()
    config = verify()
    body = source()
    compile(body,"remote.py","exec")
    if not args.apply_panel_usb:
        print("Offline verification passed")
        return
    ssh = ssh_base("127.0.0.1",12222,"arduino",ROOT/".unoq_ssh/id_ed25519",ROOT/".unoq_ssh/known_hosts")
    ssh[1:1] = ["-o","HostKeyAlias=[192.168.1.138]:2222"]
    board_ports()
    stem = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    with tunnels():
        def remote(call, label):
            src = body + "\nprint(json.dumps(" + call + "))\n"
            result = json.loads(subprocess.check_output(ssh+["python3 -B -"],input=src.encode(),timeout=35))
            with (PANEL/(stem+label+".json")).open("x") as f:
                json.dump(result,f,indent=2)
            return result
        report = remote("stage("+json.dumps(config)+")","_backup")
        ui.require(report["backup_verified"] and report["candidate_verified"],"Backup")
        params = json.dumps(dict(folder=report["folder"], original_sha256=config["before"],
                                 candidate_sha256=config["after"]))
        remote("apply_panel("+params+",False)","_preflight")
        result = remote("apply_panel("+params+",True)","_installed")
        print(result)


if __name__ == "__main__":
    main()
