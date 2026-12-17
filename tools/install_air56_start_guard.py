"""Seal the disarmed 1511/1512 service package. No drive, arm, or clear commands."""
import argparse
import json
import subprocess
import time

from air56_release_guard import check_report, require, passive_frame_progress
from air56_start_guard_service import transaction_module
from install_air56_calibration_service import SERVICE as PRIOR, ORIGINAL, verify
from install_air56_lso_timing_aspep import images, inspect_layout, programmed_hex_image, SWD
from install_air56_lso_uno_capture import ADB, install, io
from install_air56_scalar_ramp50 import board_ports
from prepare_air56_start_guard import OUT as PC, PAIR, ROOT, SERVICE_PAIR, UNO, digest
from verify_air56_start_guard import metadata, fault_updates

OUT = ROOT / "artifacts/air56_start_guard_service"
EVIDENCE = {
    PRIOR/"service_verification.json": "25fa1c18ada7690063befebdbb40783b08bbf5adf86ec5d7a52633205798a0f6",
    PRIOR/"hardware_install_r1/report.json": "fc2ef029d7fcab9744db97d399ea8ae11e38b93f1336086b463059b9f036f632",
    PRIOR/"preserved_inputs_sha256.json": "cb6ad195a2b1fc2009dd8aca5317db93c4ff8d1fa3fac3b7146821a33b5ae374",
    PC/"pc_verification.json": "35b2a0b5c6d3d96cf32a4c529964b1532003b4bb1f319d03fa1fe0828ed18f0f",
    PC/"prebuild.json": "ee5331732170c1e585d670c25fafc9fb32f0f1df4eaa689933e5578ccd2e84c9",
    PC/"zero_sensitivity.json": "9119c97cda2f9c218a82e862e470dcfbf2e58f00ccae412c4ec6bba12867c28f",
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
    proof = json.loads((PC/"pc_verification.json").read_bytes())
    meta = metadata()
    require(proof["pair"]==list(PAIR) and proof["passed"] and proof["pc_only"]
            and not proof["hardware_commands"] and proof["metadata"]==meta, "PC verification")
    require(len(proof["break_at_bootstrap"])==12 and all(
        not r["moe"] and not r["enable_writes"] and r["past"]=="0x400"
        for r in proof["break_at_bootstrap"]) and proof["normal"]["moe"]
        and len(proof["output_guards"]["paths"])==4 and proof["output_guards"]["cases_per_path"]==13
        and proof["masks"]==dict(break_only="0x400",adc_only="0x40",overlap="0x440"),"Break interlock")
    require(len(proof["software_trips"])==7 and all(
        r["outputs_off"] and r["stop_frame"]==16 for r in proof["software_trips"].values())
        and proof["stack_fixture"]["margin"]>0 and proof["pwm_windows"]==115712
        and not proof["regular_wait"]["cases_masked_in_injected_window"]
        and proof["adc_guards"]["stopped_timer"] and proof["adc_guards"]["missing_cc1"], "ADC evidence")
    fault_updates()
    v0,v1 = proof["voltage_sweeps"]
    require(v0["voltage"]==v1["voltage"] and v1["samples"]==8192 and v1["elf"]==digest(images(PC)[0])
            and all(proof["calibration"].values()),"Voltage and calibration")
    rehearsal = verify(ui=ui, service=ui, candidate=PC, pair=PAIR, previous=PRIOR,
                       prior=PRIOR/"hardware_install_r1/after_status.json")
    require(rehearsal["deployment_sha256"]=="9c22e0d7f2c6f5aa4f6f777d7f2e7414bdfdb6112c213e160cacc0a03a538876",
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
                **rehearsal, **proof["host"])
    check_report(report,PAIR,OUT)
    for name, obj in (("service_verification.json", report), ("preserved_inputs_sha256.json",protected)):
        save_once(name,(json.dumps(obj,indent=2,sort_keys=True)+"\n").encode())
    print("Verified service bundle",PAIR, len(protected),"protected files",flush=True)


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
    require(subprocess.check_output(ADB+["get-state"],text=True,timeout=8).strip()=="device","Uno ADB")
    existing=subprocess.check_output(ADB+["forward","--list"],text=True,timeout=8).splitlines()
    for port,dest in ((18080,8080),(12222,2222)):
        rows=[r.split() for r in existing if len(r.split())==3 and r.split()[1]==f"tcp:{port}"]
        if rows:
            require(rows==[[io.UNO_SERIAL,f"tcp:{port}",f"tcp:{dest}"]],"USB tunnel conflict")
        else:
            subprocess.run(ADB+["forward","--no-rebind",f"tcp:{port}",f"tcp:{dest}"],check=True,timeout=8)
    io.URL="http://127.0.0.1:18080"
    ui=transaction_module()
    a=ui.idle(io.live_status())
    time.sleep(.25)
    b=ui.idle(io.live_status())
    print("Old pair, safe, bus V, new frames", SERVICE_PAIR, b["state"],b["bp_vdc"],
          passive_frame_progress(a,b),flush=True)
    return install(out=OUT,pair=PAIR,previous_native=PRIOR,previous_uno=PRIOR/"image"/UNO,
                   previous_uno_build=SERVICE_PAIR[0],verification="service_verification.json",
                   verify_uart_startup=True,expected_caps=3,flash_native=True)


if __name__=="__main__":
    raise SystemExit(main())

