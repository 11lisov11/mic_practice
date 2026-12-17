"""Offline package and explicit USB-only 1511/1512 to 1601/1602 service change."""
import argparse
import json
import subprocess
import time
from contextlib import contextmanager

from air56_release_guard import check_report, require, passive_frame_progress
from air56_vf_scurve_service import transaction_module
from install_air56_start_guard import (OUT as PRIOR, ORIGINAL, verify, images, inspect_layout,
    programmed_hex_image, SWD, ADB, install, io, board_ports)
from prepare_air56_vf_scurve import OUT as PC, PAIR, ROOT, OLD as SERVICE_PAIR, UNO, digest, fingerprint

OUT = ROOT / "artifacts/air56_vf_scurve_service"
DIAG = ROOT / "artifacts/air56_prior_dwt_20261216_125621"
EVIDENCE = {
    PRIOR/"service_verification.json": "b4d13fc2f5bdce431a0d5297607e830730e66949a3f1caa72f65d90bbdce9d11",
    PRIOR/"hardware_install_r1/report.json": "fbab79b622cb7a06743d4f55f72a56b0e3723c71d27469b2fe339275dc6d5c61",
    PRIOR/"hardware_install_r1/after_status.json": "38d1506aa62e6f867ad5e202ddaaab1c7e4f62593f8aa2beb735fe2c32214203",
    PRIOR/"preserved_inputs_sha256.json": "1a3dd270145342394397413bd97a188cb20b037b17e1bf1b121650878af1111a",
    PC/"prebuild.json": "091dc357e0349bd40c418682b4972ee83b6307062cbdade22af6eebc215eb057",
    PC/"comparison.json": "232e86ca6c8ab40e1ed4a70de925019686a04a41eed2674014dceb5b5209c6ef",
    PC/"regression.json": "3de3ea80d1d2b69156ae5a3a8a99e1ff5e81c9890a61bc1384623302a8cd01ee",
    PC/"service_extra_checks.json": "9ae36c87a444731a00aeecc60beb36cfc136af0b3dfc5b1e4d7ea99033d7cde2",
    DIAG/"air56_off_dwt.bin": "7ef66ce1bec3ba26b1c4823462b7d3c9005700f1b44dcdba30adb1c7b82fb316",
    DIAG/"air56_off_irq_trace.bin": "fa892e57b0b53125c8c038fb788ed5f9bbc53c05dcbc34ac5f8d8023ebb82922",
    DIAG/"status.json": "25c86c23ebf83eb99258117c176697c04fed476ebf0fd759194b2f532c6a53eb",
    DIAG/"report.json": "a923096983721e043078f0da51dde04302ed7b70069d754f83076034feb597ff",
    ORIGINAL: "a89603c26f3dfa6287c304134121028db6ebdb9adeda4b58d99040530ffeea17",
}


def save_once(name, content):
    path = OUT/name
    require(path.resolve().is_relative_to(OUT.resolve()), name)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(content)
    require(path.read_bytes()==content, name)


def build():
    require(__debug__, "Assertions required")
    for path, sha in EVIDENCE.items():
        require(digest(path)==sha, str(path))
    old = json.loads((PRIOR/"service_verification.json").read_bytes())
    previous = json.loads((PRIOR/"hardware_install_r1/report.json").read_bytes())
    check_report(old, SERVICE_PAIR, PRIOR)
    ui = transaction_module()
    require(previous["passed"] and previous["pair"]==list(SERVICE_PAIR)
            and previous["hmi"]["web_files"]==ui.APPROVED
            and previous["uno_flash_readback_sha256"]==digest(PRIOR/"image"/UNO)
            and previous["nucleo_hex_readback_sha256"]==digest(images(PRIOR)[2]), "Prior installation")
    runs = [json.loads((PC/name).read_bytes()) for name in ("comparison.json","regression.json")]
    extra = json.loads((PC/"service_extra_checks.json").read_bytes())
    proof = runs[1]["result"]
    meta = dict(images=runs[1]["images"], web_server=digest(PC/"web_hmi/server.py"))
    require(fingerprint(PC)==json.loads((PC/"prebuild.json").read_bytes()),"Source files")
    for record in runs:
        require(record["pair"]==list(PAIR) and record["pc_only"] and not record["hardware_commands"]
                and record["images"]==meta["images"] and not record["installed"],"PC reports")
    for name,value in meta["images"].items():
        require(digest(PC/"image"/name)==value,name)
    require(proof["reference_sha256"]==digest(ORIGINAL) and extra["pair"]==list(PAIR),"Calibration identity")
    for hz,ms in (("5",3000),("50",21000)):
        item=runs[0]["result"]["profiles"][hz]["smooth"]
        require(item["nominal_ramp_ms"]==ms and item["max_mhz_step"]==5 and item["timer"]["timer"],"Profile")
    require(len(proof["break_at_bootstrap"])==12 and all(
        not r["moe"] and not r["enable_writes"] and r["past"]=="0x400"
        for r in proof["break_at_bootstrap"]) and proof["normal"]["moe"]
        and len(proof["output_guards"]["paths"])==4 and proof["output_guards"]["cases_per_path"]==13
        and extra["masks"]==dict(break_only="0x400",adc_only="0x40",overlap="0x440"),"Break interlock")
    require(len(proof["software_trips"])==7 and all(
        r["outputs_off"] and r["stop_frame"]==16 for r in proof["software_trips"].values())
        and proof["stack_fixture"]["margin"]>0 and proof["pwm_windows"]==115712
        and not extra["regular_wait"]["cases_masked_in_injected_window"]
        and proof["adc_guards"]["stopped_timer"] and proof["adc_guards"]["missing_cc1"], "ADC evidence")
    v0,v1 = extra["voltage_sweeps"]
    require(v0["voltage"]==v1["voltage"] and v1["samples"]==8192 and v1["elf"]==digest(images(PC)[0])
            and all(proof["calibration"].values()),"Voltage and calibration")
    rehearsal = verify(ui=ui, service=ui, candidate=PC, pair=PAIR, previous=PRIOR,
                       prior=DIAG/"status.json", target_fixture=PRIOR/"hardware_install_r1/after_status.json")
    require(rehearsal["deployment_sha256"]=="632179bd6bfe9b86b58f574d51707d751e841d40e88e343078d2be3f232cac1e",
            "Web rehearsal")
    protected = json.loads((PRIOR/"preserved_inputs_sha256.json").read_bytes())
    for name in [*old["inputs"], *("image/"+k for k in old["images_sha256"])]:
        path=PRIOR/name
        protected[path.relative_to(ROOT).as_posix()]=digest(path)
    for path, value in EVIDENCE.items():
        protected[path.relative_to(ROOT).as_posix()]=value
    for name, value in protected.items():
        require(digest(ROOT/name)==value,name)
    inputs=json.loads((PC/"prebuild.json").read_bytes())
    for name in [*inputs, *("image/"+k for k in meta["images"])]:
        save_once(name,(PC/name).read_bytes())
    for directory in (PRIOR,OUT):
        elf,hexfile,binfile=images(directory)
        inspect_layout(elf)
        programmed_hex_image(hexfile,binfile.read_bytes())
    require(ui.hashes(ui.snapshot(OUT/"web_hmi"))==ui.hashes(ui.snapshot(PC/"web_hmi")), "Web package")
    # Same trip limits, Break setup, ADC configuration and timer as the previous service.
    for name in ("Inc/air56_st_lso_limits.h","Src/main.c","Src/mc_config.c","Inc/air56_adc_pair.h"):
        require(inputs[name]==old["inputs"][name], name)
    report=dict(pair=list(PAIR), passed=True, calibration_service_only=True,
                calibration_transfer_authorized=False, original_calibration_sha256=digest(ORIGINAL),
                current_limit_A=old["current_limit_A"], DWT_limit=old["DWT_limit"],
                ADC_age_limit_us=old["ADC_age_limit_us"], protections_unchanged=True,
                startup_interlock_tested=True, added_guards=["break_latch","output_enable","bootstrap_adc_age"],
                hardware_commands=0, hardware_tests=False, web_hmi_sha256=meta["web_server"],
                inputs=inputs, images_sha256=meta["images"], packet_tests=proof["packets"],
                evidence={k.relative_to(ROOT).as_posix():v for k,v in EVIDENCE.items()},
                source_off_failure={"case":60,"cycles":4014,"failures":1},
                **rehearsal, **proof["host"])
    check_report(report,PAIR,OUT)
    for name, obj in (("service_verification.json", report), ("preserved_inputs_sha256.json",protected)):
        save_once(name,(json.dumps(obj,indent=2,sort_keys=True)+"\n").encode())
    print("Verified service bundle",PAIR, len(protected),"protected files",flush=True)


@contextmanager
def tunnels():
    def adb(*args):
        return subprocess.check_output(ADB+list(args),text=True,timeout=10).strip()
    require(adb("get-state")=="device","Uno ADB")
    existing = [r.split() for r in adb("forward","--list").splitlines()]
    added = []
    try:
        for port,dest in (("tcp:18080","tcp:8080"),("tcp:12222","tcp:2222")):
            matches=[x for x in existing if len(x)==3 and x[1]==port]
            if matches:
                require(matches==[[io.UNO_SERIAL,port,dest]],"USB tunnel conflict")
            else:
                adb("forward","--no-rebind",port,dest)
                added.append((port,dest))
        yield
    finally:
        for port,dest in reversed(added):
            if [io.UNO_SERIAL,port,dest] in [r.split() for r in adb("forward","--list").splitlines()]:
                adb("forward","--remove",port)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply-service-usb-no-start",action="store_true")
    args=parser.parse_args()
    build()
    if not args.apply_service_usb_no_start:
        return 0
    io.board_ports=board_ports
    print("USB",board_ports(),flush=True)
    require("mode=HotPlug" in SWD and "sn="+io.STLINK_SERIAL in SWD, "Probe identity")
    io.URL="http://127.0.0.1:18080"
    with tunnels():
        ui=transaction_module()
        a=ui.idle(io.live_status())
        time.sleep(.25)
        b=ui.idle(io.live_status())
        print("Source, state, bus V, new frames", SERVICE_PAIR, b["state"],b["bp_vdc"],
              passive_frame_progress(a,b),flush=True)
        return install(out=OUT,pair=PAIR,previous_native=PRIOR,previous_uno=PRIOR/"image"/UNO,
                       previous_uno_build=SERVICE_PAIR[0],verification="service_verification.json",
                       verify_uart_startup=True,expected_caps=3,flash_native=True)


if __name__=="__main__":
    raise SystemExit(main())
