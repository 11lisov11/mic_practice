"""Linux web files only. No command, MCU upload, output or calibration APIs."""
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import urllib.request
import uuid

FILES = ("server.py", "static/app.js", "static/style.css", "static/index.html")
APPROVED = {
    "server.py": "d71361cf56c5d9c52f3d141ac557dfa529119ea2b6fdd87883397780038905a3",
    "static/app.js": "f6f6fda431a8dcc14ddc720df3d378f1bc103c3c6e85261e33fcfb8d6405d802",
    "static/index.html": "f113946161caedffc8c4b3f059c6047caed4840358f03b08792e6d688bf3060b",
    "static/style.css": "e4e389026ace0dccf14d4ad49867b1edd7435401d6c222ff224982308941a55d",
}
ROOT = Path("/home/arduino/ArduinoApps/UNOQ_MOTOR/web_hmi")
CAL = Path("/home/arduino/.config/mic-ai/vbus_calibration.json")
BEFORE = {
    "server.py": "8898763fa25291ea4c8d596fced63a69b9642572fa21e4f509eebd63a8f9866d",
    "static/app.js": "5086306dd9f73dd772207e71cb82f7bc396d557fcc53ae83ad3c1fb96dd674b2",
    "static/index.html": "35debdc6bd9b391332bed1b3cdf0254d58a6395e1408391c1858b2de2d4a4d17",
    "static/style.css": "a9ee1bbb27b27482609436d9f768a3953501679fc8ef1dfafcc7545e04c4697e",
}


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def idle(d):
    expected = dict(fw_build=2026121503, mc_fw_build=2026121502, state="SAFE",
                    state_code=0, pwm=0, run_id=0, hmi_hv_armed=0, hmi_local_stop_latched=0,
                    estop=0, bp_status=9, mc_status=9, bp_fault=5, mc_fault=5,
                    mc_diag_valid=1, mc_fault_live_mask_available=True, mc_fault_reason=8,
                    mc_fault_current_mask=4, mc_fault_occurred_mask=4, mc_fault_motor_state=10,
                    mc_fault_mask_scope="live_and_occurred", research_native_valid=1,
                    research_native_caps=3, bp_softstart_ready=0, rpc_schema_version=3,
                    mc_capabilities=1, bp_mcsdk_telemetry=1, hmi_vbus_hv_calibrated=1,
                    bp_vbus_valid=1, bp_temp_valid=1, bp_temp_fault=0, precharge=0, pfc=0,
                    brake=0, bp_ext=0, mc_transport_fault=0, bp_transport_fault=0,
                    mc_bad_cnt=0, mc_bad_sequence=0, mc_bad_integrity=0, mc_uart_error_flags=0,
                    mc_last_uart_error_flags=0, uno_tx_short_writes=0, foc_experiment_flags=1)
    for k, v in expected.items():
        require(type(d.get(k)) is type(v) and d[k] == v, "Unexpected " + k)
    for key in ("mc_age_ms", "bp_age_ms", "mc_rsp_age_ms", "bp_rsp_age_ms",
                "bp_vbus_age_ms", "bp_temp_age_ms"):
        require(type(d.get(key)) is int and 0 <= d[key] < 300, key)
    for key, limit in (("vdc", 2), ("bp_vdc", 2), ("bp_vbus_raw", 20)):
        require(type(d.get(key)) in (int, float) and 0 <= d[key] <= limit, key)
    require(type(d.get("bp_temp_c")) in (int, float) and math.isfinite(d["bp_temp_c"]), "temperature")
    require(type(d.get("bp_seq")) is int and 0 <= d["bp_seq"] <= 255
            and d["bp_seq"] == d.get("mc_live_reply_sequence") == d.get("mc_seq"), "sequence")
    sd = d.get("mc_sd_live") or {}
    require(sd.get("available") is True and sd.get("level") == "HIGH" and
            sd.get("break_irq_enabled") is True and sd.get("config_ok") is True, "SD / Break")
    return d


def hashes(files):
    return {key: hashlib.sha256(value).hexdigest() for key, value in files.items()}


def snapshot(root):
    for key in FILES:
        path = root/key
        require(path.is_file() and path.resolve() == root.resolve()/key, key)
    return {key: (root/key).read_bytes() for key in FILES}


def replace_file(path, data):
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    pending = Path(f.name)
    try:
        with f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            pending.chmod(path.stat().st_mode & 0o777)
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def transaction(root, files, previous, guard, restart, verify):
    old = snapshot(root)
    require(hashes(old) == previous and set(files) == set(FILES), "Installation changed")
    guard()
    backup = root/"backups"/("air56_ui_" + uuid.uuid4().hex)
    require(backup.parent.resolve() == root.resolve()/"backups", "Backup location")
    (backup/"static").mkdir(parents=True, mode=0o700)
    backup.chmod(0o700)
    for key in FILES:
        (backup/key).write_bytes(old[key])
    require(snapshot(backup) == old and snapshot(root) == old, "Backup verification")
    guard()
    changed = []
    try:
        for key in FILES:
            replace_file(root/key, files[key])
            changed.append(key)
        require(snapshot(root) == files, "Installed file readback")
        restart()
        verify()
    except Exception as error:
        for key in reversed(changed):
            replace_file(root/key, old[key])
        require(snapshot(root) == old, "Rollback readback failed at " + str(backup))
        if changed:
            restart()
        raise RuntimeError("Prior files restored from " + str(backup)) from error
    return backup


def service_pid():
    def prop(name):
        return subprocess.check_output(["systemctl", "show", "-p", name, "--value",
                                        "unoq-hmi.service"], text=True).strip()
    pid = int(prop("MainPID"))
    proc = Path("/proc")/str(pid)
    require(pid > 1 and prop("Restart") == "always" and proc.stat().st_uid == os.geteuid()
            and (proc/"cwd").resolve() == ROOT
            and b"server.py" in (proc/"cmdline").read_bytes().split(bytes(1)), "HMI owner")
    return pid


def get(path):
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            "http://127.0.0.1:8080/" + path, timeout=3) as response:
        return response.read()


def current():
    response = json.loads(get("api/status"))
    require(response.get("ok") is True, "Status unavailable")
    return idle(response["data"])


def update(files, apply):
    import types
    import sys
    require(type(apply) is bool and hashes(files) == APPROVED, "Candidate hashes")
    module = types.ModuleType("air56_candidate")
    module.__file__ = str(ROOT/"server.py")
    sys.modules[module.__name__] = module
    exec(compile(files["server.py"], module.__file__, "exec"), module.__dict__)
    calibration = CAL.read_bytes()
    original_pid = service_pid()

    def guard():
        d = current()
        require(service_pid() == original_pid, "HMI process changed")
        require(CAL.read_bytes() == calibration and module.VbusCalibrationStore(str(CAL)).is_valid(d),
                "Calibration mismatch")
        require(module.air56_operator_profile(d)[0] is None and not module.air56_clear_available(d),
                "Undervoltage interlock")
        return d

    def restart():
        pid = service_pid()
        os.kill(pid, signal.SIGTERM)
        for _ in range(60):
            time.sleep(.5)
            try:
                if service_pid() != pid and current()["run_id"] == 0:
                    return
            except (OSError, ValueError, RuntimeError):
                continue
        raise RuntimeError("HMI restart not confirmed")

    def verify():
        d = current()
        require(d.get("air56_operator_schema") == 1 and d.get("air56_duration_s") is None
                and d.get("air56_clear_available") is False, "Unexpected controls")
        require(CAL.read_bytes() == calibration, "Calibration changed")
        for key, url in (("static/index.html", ""), ("static/app.js", "app.js"),
                         ("static/style.css", "style.css")):
            require(get(url) == files[key], key)

    before = guard()
    require(hashes(snapshot(ROOT)) == BEFORE, "Unexpected installed version")
    backup = transaction(ROOT, files, BEFORE, guard, restart, verify) if apply else None
    return dict(preflight=True, installed=bool(backup), backup=str(backup) if backup else None,
                calibration_unchanged=calibration == CAL.read_bytes(), before_run_id=before["run_id"],
                after_run_id=current()["run_id"], web_files=hashes(snapshot(ROOT)), actuation_commands=0)
