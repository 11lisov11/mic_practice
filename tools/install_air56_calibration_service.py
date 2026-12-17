"""Prepare the disarmed service release. Hardware changes require an explicit flag."""
import argparse
import json
from pathlib import Path
import tempfile

from air56_release_guard import check_report, require, verify_tick_interval
from install_air56_lso_timing_aspep import images, inspect_layout, programmed_hex_image
from install_air56_lso_uno_capture import install, io
from install_air56_operator_hmi import snapshot_swd
from install_air56_scalar_ramp50 import board_ports
from prepare_air56_calibration_hmi import BASE, ORIGINAL, OUT, PAIR, ROOT, digest, prepare
from verify_air56_service_update import verify

RELEASE = BASE.parent/"air56_live_faults_release"
SERVICE = BASE.parent/"air56_calibration_service"
EVIDENCE = {
    RELEASE/"verification.json": "0286ffa2b4a5949a25f48b8eb16f4a0672a4ef9f56bbd20d59ded6841a2aa49d",
    BASE/"pc_verification.json": "0b0432418da6f075689f1acc034ab040d1ae9923014098c66a56568629100c7d",
    BASE/"vbus_and_timing.json": "d030df6a3e0b15ae95123380499500e06beadd48473848844a710c9a45c87d64",
    OUT/"calibration_pc.json": "f1761ee7bd48208ad6a6ae2bc3abe5a7cbad9a0577a2f10cf567f4109b86753b",
    OUT/"read_only_compatibility.json": "6a84f3072d71ca0f9215982c517ff1b84ad1fc497cc11febec2ae4a3d5b78f68",
}


def save_once(name, data):
    dst = SERVICE/name
    require(dst.resolve().is_relative_to(SERVICE.resolve()), name)
    dst.parent.mkdir(exist_ok=True, parents=True)
    if not dst.exists():
        with dst.open("xb") as file:
            file.write(data)
    require(dst.read_bytes()==data, name)


def build():
    require(__debug__, "Enable assertions")
    for path,sha in EVIDENCE.items():
        require(digest(path)==sha, str(path))
    old, proof, timing, cal, dry = [json.loads(p.read_bytes()) for p in EVIDENCE]
    check_report(old,(2026121503,2026121502),RELEASE)
    check_report(proof,PAIR,BASE)
    require(proof["pc_only"] and not proof["calibration_transfer_authorized"]
            and timing["equal_digital_response"] and not timing["physical_adc_verified"]
            and timing["new_elf_sha256"]==proof["images_sha256"][images(BASE)[0].name], "ADC evidence")
    require(cal["pair"]==dry["proposed"]==list(PAIR) and cal["packet_tests"]==proof["packet_tests"]
            and cal["old_rejection_reproduced"] and cal["mixed_peers_rejected"]
            and dry["reference_accepted"] and cal["reference_accepted"] and dry["sidecar_absent"]
            and dry["source_unchanged"] and cal["original_unmodified"] and dry["candidate_status_simulated"]
            and not dry["candidate_hv_calibrated"] and not cal["before_working_check_hv"]
            and dry["source_sha"]==digest(ORIGINAL)==cal["original_sha256"]
            and dry["server_sha256"]==cal["inputs"]["web_hmi/server.py"], "Calibration evidence")
    with tempfile.TemporaryDirectory() as work:
        require(prepare(Path(work))==cal["inputs"],"Rebuilt HMI")
    rehearsal=verify()
    protected=json.loads((RELEASE/"preserved_inputs_sha256.json").read_bytes())
    for directory,source in ((RELEASE,old),(BASE,proof)):
        for name,value in {**source["inputs"],**{"image/"+k:v for k,v in source["images_sha256"].items()}}.items():
            protected[(directory/name).relative_to(ROOT).as_posix()]=value
    for path in [*EVIDENCE,ORIGINAL,OUT/"usb_prior.json",ROOT/"tools/flash_verify_unoq_history_hold.cfg",
                 ROOT/"tools/verify_restart_unoq_sketch.cfg",ROOT/"tools/unoq_idle_rpc_RAM_readonly.cfg"]:
        protected[path.relative_to(ROOT).as_posix()]=digest(path)
    for name,value in protected.items():
        require(digest(ROOT/name)==value,name)
    inputs={k:v for k,v in proof["inputs"].items() if k.startswith(("UNOQ_MOTOR/","libraries/","Src/","Inc/"))}
    for name in inputs:
        save_once(name,(BASE/name).read_bytes())
    for name in proof["images_sha256"]:
        save_once("image/"+name,(BASE/"image"/name).read_bytes())
    for name in cal["inputs"]:
        save_once(name,(OUT/name).read_bytes())
    for directory in (RELEASE,SERVICE):
        elf,hexfile,binfile=images(directory)
        inspect_layout(elf)
        programmed_hex_image(hexfile,binfile.read_bytes())
    keys=("current_limit_A","DWT_limit","ADC_age_limit_us","protections_unchanged",
          "archive_defers_ack_for_page_315","first_break_preserved","software_interlocks_checked",
          "adc_timeout_checked","scheduled_off_test","PC_scalar_5","PC_scalar_50")
    report=dict(pair=list(PAIR),calibration_service_only=True,calibration_transfer_authorized=False,
        original_calibration_sha256=digest(ORIGINAL),web_hmi_sha256=dry["server_sha256"],
        images_sha256=proof["images_sha256"],inputs={**inputs,**cal["inputs"]},
        packet_tests=cal["packet_tests"],hardware_commands=0,hardware_tests=False,
        evidence={k.relative_to(ROOT).as_posix():v for k,v in EVIDENCE.items()},
        **rehearsal,**{k:proof[k] for k in keys},passed=True)
    check_report(report,PAIR,SERVICE)
    for name,data in (("service_verification.json",report),("preserved_inputs_sha256.json",protected)):
        save_once(name,(json.dumps(data,indent=2,sort_keys=True)+"\n").encode())
    print("Verified service bundle",PAIR, len(protected),"protected files",flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply-service-usb-no-start",action="store_true")
    args=parser.parse_args()
    build()
    if not args.apply_service_usb_no_start:
        return 0
    io.board_ports=board_ports
    io.URL="http://127.0.0.1:18080"
    ports=board_ports()
    first,last=snapshot_swd(),snapshot_swd()
    print(ports,first,last,verify_tick_interval(first,last),flush=True)
    return install(out=SERVICE,pair=PAIR,previous_native=RELEASE,
        previous_uno=RELEASE/"image/UNOQ-LSO_CAPTURE.elf-zsk.bin",previous_uno_build=2026121503,
        verification="service_verification.json",verify_uart_startup=True,expected_caps=3,flash_native=True)


if __name__=="__main__":
    raise SystemExit(main())
