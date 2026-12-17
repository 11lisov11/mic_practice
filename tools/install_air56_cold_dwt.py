"""Offline package and explicit USB-only 1601/1602 to 1603/1604 service change."""
import argparse
import json
import subprocess
import time
from contextlib import contextmanager

from air56_release_guard import check_report, require, passive_frame_progress
from air56_cold_dwt_service import transaction_module
from install_air56_vf_scurve import (OUT as PRIOR, ORIGINAL, verify, images, inspect_layout,
    programmed_hex_image, SWD, ADB, install, io, board_ports)
from prepare_air56_cold_dwt import OUT as PC, PAIR, ROOT, OLD as SERVICE_PAIR, UNO, digest, fingerprint

OUT = ROOT / "artifacts/air56_cold_dwt_service"
EVIDENCE = {
    PRIOR/"service_verification.json": "92e17b40721de4e76f3affdaa4e6e850dabfde8e22dadf5db59ce5a4d66f57ba",
    PRIOR/"hardware_install_r1/report.json": "7cb95eabe919d2962f070972b2f366fc2a411aab71c37ff82c2080595b6255f1",
    PRIOR/"hardware_install_r1/after_status.json": "c0977f28e52d21c04060a87b1bc17e0db627ba67465318fdee29135e33801020",
    PRIOR/"preserved_inputs_sha256.json": "9a7496db8441c1121d8aa3b1cafd78bcae084bca7d6954768bbf24e5fed77bd8",
    PC/"prebuild.json": "485b9b11a1813cce2ccba6a69e140f28f49bec63a5be144508ef539d36db55a1",
    PC/"regression.json": "46bc9fe14ecebaa38ae3a62dc437f909907e592c72a3f73d03b940320b626b1a",
    PC/"cold_dwt.json": "142812f6710c8fe2aab85fb5a6ebed3b44bd86d1f04cf7c5d607d6519e3dee61",
    PC/"service_extra_checks.json": "92ceaf86156bafa790ee3fca5d171bd93e9036ad25a54f8351c05368079b350b",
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
    run = json.loads((PC/"regression.json").read_bytes())
    cold = json.loads((PC/"cold_dwt.json").read_bytes())
    extra = json.loads((PC/"service_extra_checks.json").read_bytes())
    proof = run["result"]
    meta = dict(images=run["images"], web_server=digest(PC/"web_hmi/server.py"))
    require(fingerprint(PC)==json.loads((PC/"prebuild.json").read_bytes()),"Source files")
    require(run["pair"]==cold["pair"]==list(PAIR) and run["pc_only"] and not run["hardware_commands"]
            and not run["installed"] and cold["pc_only"] and not cold["hardware_cycles_verified"]
            and cold["elf_sha256"]==digest(images(PC)[0]) and cold["feedback_matches"]==1536
            and cold["scheduler"]["iterations"]==512 and cold["scheduler"]["pwm_interlock"]
            and cold["after"]["case60_first"]<cold["before"]["case60_first"]
            and not cold["after"]["memset_calls"] and cold["ccm_free"]>=0
            and cold["wire"]==dict(paths=3,frames=15,injected_totals=[4000,4001,4011,4014,9600])
            and cold["observer"]["observer_steps"]==24576 and cold["field"]["cases"]==945,
            "Cold DWT regression")
    for name,value in meta["images"].items():
        require(digest(PC/"image"/name)==value,name)
    require(proof["reference_sha256"]==digest(ORIGINAL) and extra["pair"]==list(PAIR),"Calibration identity")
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
                       prior=PRIOR/"hardware_install_r1/after_status.json", target_fixture=PRIOR/"hardware_install_r1/after_status.json")
    require(rehearsal["deployment_sha256"]=="2b3dbee586f0647a74728dab63905820880bbc7c1eb99cc3a554f599840a2d96",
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
    for name in ("Inc/air56_st_lso_limits.h","Src/main.c","Src/mc_config.c","Inc/air56_adc_pair.h",
                 "Src/stm32g4xx_mc_it.c","Src/mc_interface.c","Inc/air56_vf_scurve.h"):
        require(inputs[name]==old["inputs"][name], name)
    report=dict(pair=list(PAIR), passed=True, calibration_service_only=True,
                calibration_transfer_authorized=False, original_calibration_sha256=digest(ORIGINAL),
                current_limit_A=old["current_limit_A"], DWT_limit=old["DWT_limit"],
                ADC_age_limit_us=old["ADC_age_limit_us"], protections_unchanged=True,
                startup_interlock_tested=True, added_guards=["break_latch","output_enable","bootstrap_adc_age"],
                hardware_commands=0, hardware_tests=False, web_hmi_sha256=meta["web_server"],
                inputs=inputs, images_sha256=meta["images"], packet_tests=proof["packets"],
                evidence={k.relative_to(ROOT).as_posix():v for k,v in EVIDENCE.items()},
                cold_dwt_verified=True,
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
