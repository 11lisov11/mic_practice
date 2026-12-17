"""Offline package and explicit USB-only 1603/1604 to 1605/1606 service change."""
import argparse
import json
import time

from air56_release_guard import check_report, require, passive_frame_progress
from air56_tim1_service import transaction_module
from install_air56_cold_dwt import (OUT as PRIOR, ORIGINAL, verify, images, inspect_layout,
    programmed_hex_image, SWD, install, io, board_ports, tunnels, ROOT)
from prepare_air56_tim1_diag import OUT as PC, PAIR, OLD as SERVICE_PAIR, UNO, digest, fingerprint, INC

OUT = ROOT / "artifacts/air56_tim1_diag_service"
PANEL = ROOT / "artifacts/air56_compact_pc"
EVIDENCE = {
    PRIOR/"service_verification.json":"89469768bb6b6df0f746aeb053545713b920017373f112a10d33819e1c54d84f",
    PRIOR/"hardware_install_r1/report.json":"02d2d35c76170243355a4acd543b9826b34f6683895ecff717354a475751178c",
    PRIOR/"preserved_inputs_sha256.json":"3810f25d1e11bed51597b1f6f8ab1769a6469d8d4346f25963cd1d790955af4d",
    PC/"prebuild.json":"4161268545087c2b633c0fbe2e4f08700390a8192ec6ddc45a4325956bacc232",
    PC/"regression.json":"3ee53a32d190cb78afa32b67dcc03854c1e65f1463efcb85360313dc7857306c",
    PC/"service_extra_checks.json":"4a9ad9c12ea796bdb09ef5b68628341d6b5295a2166beef95a42982c841d8b47",
    PC/"diag_checks.json":"285e0ca4ebb3ddfc3b7acd26d1a6716af9305b7c7b4715e289fb583500f344ba",
    PC/"usb_prior.json":"267c135da66af042f96ee7f645ee150e987cea85c75255254995dc1c4b1af066",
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
    cold = json.loads((PC/"diag_checks.json").read_bytes())
    extra = json.loads((PC/"service_extra_checks.json").read_bytes())
    proof = run["result"]
    meta = dict(images=run["images"], web_server=digest(PC/"web_hmi/server.py"))
    require({**fingerprint(PC),INC:digest(PC/INC)}==json.loads((PC/"prebuild.json").read_bytes()),"Source files")
    require(run["pair"]==cold["pair"]==list(PAIR) and run["pc_only"] and not run["hardware_commands"]
            and not run["installed"] and cold["pc_only"] and not cold["hardware_cycles_verified"]
            and extra["elf"]==digest(images(PC)[0]) and cold["off_comparisons"]==1536
            and cold["images"]==run["images"] and cold["ccm_free"]>=0 and cold["sram_headroom_after_linker_reserve"]>0
            and cold["uart"]==dict(pages=305,records=20,cross_checked=2,simulated_frames=80000)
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
    require(rehearsal["deployment_sha256"]=="1d0f730497ba179b7413c3bf6a377eb4faf0044deac71493aee1f42dff00351a",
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
                cold_dwt_verified=True,tim1_diag_verified=True,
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
