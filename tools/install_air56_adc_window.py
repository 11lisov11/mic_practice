"""Offline package and explicit USB-only 1605/1606 to 1607/1608 service change."""
import argparse
import json
import time

from air56_release_guard import check_report, require, passive_frame_progress
from air56_adc_window_service import transaction_module
from install_air56_tim1_diag import (OUT as PRIOR, ORIGINAL, verify, images, inspect_layout,
    programmed_hex_image, SWD, install, io, board_ports, tunnels, ROOT)
from prepare_air56_adc_window import (OUT as PC, PAIR, OLD as SERVICE_PAIR, UNO, digest,
    files, RCM, TASK, IRQ, WIRE, PINS, regular, tasks, irq, wire)

OUT = ROOT / "artifacts/air56_adc_window_service"
PANEL = PRIOR
EVIDENCE = {
    PRIOR/"service_verification.json": "d5bfdd52d7dca7a5431cf27ba6b4ebb1203df098feb9109342c9b442ea2f1b7b",
    PRIOR/"hardware_install_r1/report.json": "628a4468169fbaab681971ab01950eb33d1a1685bc02c8696a1f3dc40161f277",
    PRIOR/"preserved_inputs_sha256.json": "7f467b29b4c9548e5001cc4199b1c4295a8a4452b25ad92bb0339c3d69330c2b",
    PC/"prebuild.json": "230b0b8a509e44d9b5b80638be88e01fdcc4869c4451ee09760fbd082912a906",
    PC/"regression.json": "b5c4225d53ab5b5e05d29f60c965cf6099a39bc2da97912b27dcfe69ba0dd69f",
    PC/"service_extra_checks.json": "3ea6d10179b14edf114285438ff26048c7879cb6eeced5aa6243af33f832f830",
    PC/"verification.json": "89340d4ecc1f61f390c05e72d0e696f8eb63a2feded6f353cf85ca5928332cc5",
    PC/"sim_uart_check.json": "6e76ab8eebefca403e50c8417adc01beb91e074b441564caec753967a986fce2",
    PC/"timer_compare.json": "ce7df07ef851b22fdbfb45cdc2f27a3b57d875a15022a7a4b805a80ea3b85b39",
    PC/"usb_prior.json": "989e2a84fc9edfacc3efe1f5f67f55a799815f7f5f3e20a0ef7c9381b11a43d4",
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
            and ui.hashes(ui.snapshot(PANEL/"web_hmi"))==ui.APPROVED
            and previous["uno_flash_readback_sha256"]==digest(PRIOR/"image"/UNO)
            and previous["nucleo_hex_readback_sha256"]==digest(images(PRIOR)[2]), "Prior installation")
    run = json.loads((PC/"regression.json").read_bytes())
    cold = json.loads((PC/"verification.json").read_bytes())
    extra = json.loads((PC/"service_extra_checks.json").read_bytes())
    proof = run["result"]
    meta = dict(images=run["images"], web_server=digest(PC/"web_hmi/server.py"))
    require(files(PC)==json.loads((PC/"prebuild.json").read_bytes()),"Source files")
    require(run["pair"]==cold["pair"]==list(PAIR) and run["pc_only"] and not run["hardware_commands"]
            and not run["installed"] and cold["pc_only"] and not cold["installed"]
            and extra["elf"]==digest(images(PC)[0]) and cold["same_off_vectors"]==1536
            and cold["images"]==run["images"] and cold["ccm_remaining"]>=0 and cold["sram_after_reserve"]>0
            and not cold["blocked_write"] and len(cold["sqr1_after"])==18
            and cold["2026121606"]["post_trip_ccr_writes"]==28
            and cold["2026121608"]["post_trip_ccr_writes"]==0
            and all(cold[k]["trip_at"]==16 and cold[k]["first_fault"]==64 for k in ("2026121606","2026121608"))
            and json.loads((PC/"sim_uart_check.json").read_bytes())==dict(pages=306,records=20,cross_checked=2,simulated_frames=80000)
            and cold["modes"]==3 and not cold["probe"]["tim1_writes"]
            and extra["profiles"][0]==extra["profiles"][1]
            and extra["wire"]==dict(paths=3,frames=15,injected_totals=[4000,4001,4011,4014,9600])
            and extra["observer"]["observer_steps"]==24576 and extra["field"]["cases"]==945,
            "TIM1 and OFF regression")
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
    rehearsal = verify(ui=ui, service=ui, candidate=PC, pair=PAIR, previous=PANEL,
                       prior=PC/"usb_prior.json", target_fixture=PC/"usb_prior.json")
    require(rehearsal["deployment_sha256"]=="693aa505133e4b7302fe53dad577e29e80860fb577e554ced253a754b89c4e00",
            "Web rehearsal")
    protected = json.loads((PRIOR/"preserved_inputs_sha256.json").read_bytes())
    for name in [*old["inputs"], *("image/"+k for k in old["images_sha256"])]:
        path=PRIOR/name
        protected[path.relative_to(ROOT).as_posix()]=digest(path)
    for key,value in ui.APPROVED.items():
        protected[(PANEL/"web_hmi"/key).relative_to(ROOT).as_posix()]=value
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
    for name, transform in ((RCM, regular),(TASK, tasks),(IRQ, irq),(WIRE, wire)):
        require(transform((PRIOR/name).read_text(encoding="utf-8"))==
                (OUT/name).read_text(encoding="utf-8"), name)
    require(digest(ROOT/"tools/air56_pin_evidence.inc")==inputs[PINS], PINS)
    for name in ("Inc/air56_st_lso_limits.h","Src/main.c","Src/mc_config.c","Inc/air56_adc_pair.h",
                 "Src/mc_interface.c","Inc/air56_vf_scurve.h"):
        require(inputs[name]==old["inputs"][name], name)
    report=dict(pair=list(PAIR), passed=True, calibration_service_only=True,
                calibration_transfer_authorized=False, original_calibration_sha256=digest(ORIGINAL),
                current_limit_A=old["current_limit_A"], DWT_limit=old["DWT_limit"],
                ADC_age_limit_us=old["ADC_age_limit_us"], protections_unchanged=True,
                startup_interlock_tested=True, added_guards=["break_latch","output_enable","bootstrap_adc_age"],
                hardware_commands=0, hardware_tests=False, web_hmi_sha256=meta["web_server"],
                inputs=inputs, images_sha256=meta["images"], packet_tests=proof["packets"],
                evidence={k.relative_to(ROOT).as_posix():v for k,v in EVIDENCE.items()},
                cold_dwt_verified=True,tim1_diag_verified=True,adc_window_verified=True,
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
