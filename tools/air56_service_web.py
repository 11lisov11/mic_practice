"""Service-only web transaction for 1505/1506. Never operate the motor."""


def service_status(data):
    pair = data.get("fw_build"), data.get("mc_fw_build")
    if pair != (2026121505, 2026121506):
        raise RuntimeError("Unexpected service firmware pair")
    for key, value in dict(state="SAFE",pwm=0,hmi_hv_armed=0,run_id=0,
                           hmi_vbus_hv_calibrated=0,hmi_vbus_reference_accepted=1,
                           air56_operator_schema=1,mc_fault_current_mask=4,
                           bp_vbus_valid=1,mc_transport_fault=0).items():
        if type(data.get(key)) is not type(value) or data[key] != value:
            raise RuntimeError("Service state mismatch: " + key)
    if (data.get("air56_duration_s") is not None or not 0 <= data.get("bp_vdc",999) < 20
            or not 0 <= data.get("mc_age_ms",999) < 300
            or not 0 <= data.get("bp_vbus_age_ms",999) < 300):
        raise RuntimeError("Service voltage or freshness mismatch")


def require_service_check(record):
    if not isinstance(record,dict):
        raise RuntimeError("Service preflight unavailable")
    for name in ("server_verified","reference_accepted","working_check_pending","sidecar_absent",
                 "old_panel_verified","no_start","calibration_unchanged"):
        if record.get(name) is not True:
            raise RuntimeError("Calibration service preflight rejected: "+name)
    if record.get("calibration_valid_for_pair") is not False:
        raise RuntimeError("Expected unqualified working point")


def deploy_service(cfg, action, ui):
    import base64
    import hashlib
    import json
    import os
    from pathlib import Path
    import signal
    import sys
    import time
    import types

    ui.require(action in ("check","apply") and Path(cfg["root"]) == ui.ROOT and
               Path(cfg["cal"]) == ui.CAL, "Service arguments")
    files = {k:base64.b64decode(v,validate=True) for k,v in cfg["static_files"].items()}
    files["server.py"] = Path(cfg["candidate"]).read_bytes()
    ui.require(set(files) == set(ui.FILES) and ui.hashes(files) == cfg["new_hashes"], "Web checksum")
    module = types.ModuleType("air56_service")
    module.__file__ = str(ui.ROOT/"server.py")
    sys.modules[module.__name__] = module
    exec(compile(files["server.py"],module.__file__,"exec"),module.__dict__)
    pid = ui.service_pid()
    status = cfg["prospective_identity"]
    def guard():
        ui.require(pid == ui.service_pid(), "HMI restarted during stage")
        store = module.VbusCalibrationStore(str(ui.CAL))
        record = dict(server_verified=True, reference_accepted=store.accepts_reference(status),
            working_check_pending=store.snapshot(status)["reason"]=="reference verified; operating voltage check pending",
            calibration_valid_for_pair=store.is_valid(status), sidecar_absent=not os.path.lexists(store.path),
            old_panel_verified=ui.hashes(ui.snapshot(ui.ROOT))==ui.APPROVED,
            no_start=module.air56_operator_profile(status)[0] is None and not status["hmi_hv_armed"]
                     and status["run_id"] == status["pwm"] == 0,
            calibration_unchanged=hashlib.sha256(ui.CAL.read_bytes()).hexdigest()==cfg["cal_sha"])
        require_service_check(record)
        return record
    result = guard()
    if action=="check":
        ui.current()
        return result

    def restart():
        old = ui.service_pid()
        os.kill(old,signal.SIGTERM)
        for _ in range(60):
            time.sleep(.5)
            try:
                if ui.service_pid()!=old and json.loads(ui.get("api/status")).get("ok") is True:
                    return
            except (OSError,ValueError,RuntimeError):
                continue
        raise RuntimeError("HMI restart unavailable")

    def verify():
        for name, uri in (("index.html",""),("app.js","app.js"),("style.css","style.css")):
            ui.require(ui.get(uri)==files["static/"+name],"Wrong HTTP content: "+name)
        ui.require(hashlib.sha256(ui.CAL.read_bytes()).hexdigest()==cfg["cal_sha"],"Calibration changed")
        # A restarted RPC client can answer HTTP before its first complete frame.
        for attempt in range(20):
            payload=json.loads(ui.get("api/status"))
            state=payload.get("data") or {}
            if payload.get("ok") is True and state.get("mc_fw_build"):
                service_status(state)
                return
            time.sleep(.25)
        raise RuntimeError("No complete status after HMI restart")

    folder = ui.transaction(ui.ROOT,files,ui.APPROVED,guard,restart,verify)
    return dict(result, backup=str(folder),deployed=True,web_files=ui.hashes(ui.snapshot(ui.ROOT)))


def script():
    from pathlib import Path
    return (Path(__file__).with_name("air56_hmi_transaction.py").read_text(encoding="utf-8")
            + "\n" + Path(__file__).read_text(encoding="utf-8")
            + "\nimport sys\nprint(json.dumps(deploy_service(json.loads(Path(sys.argv[1]).read_bytes()),"
            "sys.argv[2],sys.modules[__name__])))\n")
