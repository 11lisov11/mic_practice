"""Confirm saved images and the installed panel without activation commands."""
import json
from pathlib import Path

from check_air56_guard_off import main as check_pins
from air56_passive_logic_1506 import observe
from install_air56_cold_dwt import (PAIR, OUT, PRIOR, ROOT, UNO, ORIGINAL, images, digest,
                                      transaction_module, require)


def review():
    folders = [p for p in OUT.glob("hardware_install_r*") if (p/"flash_intent.json").exists()]
    require(len(folders)==1,"Single programming attempt")
    folder = folders[0]
    report = json.loads((folder/"report.json").read_bytes())
    require(report["passed"] and report["pair"] == list(PAIR) and report["DWT"]["passed"]
            and report["cold_uart"]["qualified"] and report["previous_web_verified"], "Installation")
    require(all(report[k]==0 for k in ("START","ARM","CLEAR")), "No activation")
    verified = {}
    for file, expected in (("previous_nucleo_full_flash.bin",images(PRIOR)[2]),
                           ("previous_uno_sketch.bin",PRIOR/"image"/UNO),
                           ("nucleo_1604_flash_readback.bin",images(OUT)[2]),
                           ("uno_1603_flash_readback.bin",OUT/"image"/UNO)):
        path = folder/file
        contents, binary = path.read_bytes(), expected.read_bytes()
        if file=="previous_nucleo_full_flash.bin":
            require(len(contents)==131072 and contents.startswith(binary),file)
        else:
            require(contents==binary,file)
        verified[file] = dict(sha256=digest(path),bytes=len(contents),matched_bytes=len(binary))
    ui=transaction_module()
    require(ui.hashes(ui.snapshot(folder/"previous_web"))==ui.APPROVED, "Previous panel")
    require(report["hmi"]["web_files"]==ui.hashes(ui.snapshot(OUT/"web_hmi")), "Current panel")
    for marker in ("cal_before.log","cal_after.log"):
        require((folder/marker).read_text().split()[0]==digest(ORIGINAL),marker)
    pins=check_pins(pair=PAIR, service=OUT, transaction=transaction_module)
    samples=json.loads((pins/"result.json").read_bytes())
    status=observe()
    ui.service_status(status)
    require(status["algorithm_fast_cycles"]==report["DWT"]["max_cycles"]
            and status["mc_bad"]==0 and status["hmi_hv_started"]==0, "Live diagnostics")
    require("off_peak" in status and status["off_peak"] is None, "OFF peak diagnostic")
    data=dict(pair=PAIR,verified=verified,calibration_sha256=digest(ORIGINAL),
              previous_panel=report["hmi"]["backup"], report_sha256=digest(folder/"report.json"),
              gpio_result=(pins/"result.json").relative_to(ROOT).as_posix(),
              frames=[r["new_frames"] for r in samples["checks"]],
              status={k:status[k] for k in ("fw_build","mc_fw_build","linux_boot_id","off_peak","bp_vdc","mc_age_ms","state",
                   "pwm","run_id","mc_sd_live","mc_bad","mc_fault_current_mask","mc_fault_occurred_mask",
                   "hmi_hv_armed","hmi_hv_started","foc_timing_fault","algorithm_fast_cycles",
                   "hmi_vbus_hv_calibrated","hmi_vbus_reference_accepted","hmi_vbus_calibration_reason")})
    with (folder/"review.json").open("x",encoding="utf-8") as file:
        json.dump(data,file,ensure_ascii=False,indent=2)
    print(json.dumps(data,ensure_ascii=False))


if __name__=="__main__":
    review()
