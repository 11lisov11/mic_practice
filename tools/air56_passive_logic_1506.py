"""Passive Saleae capture with read-only Uno status. No programming or control API."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shlex
import struct
import subprocess
import time

from saleae import automation
from install_air56_scalar_ramp50 import board_ports, io
from air56_service_web import service_status
from air56_release_guard import diagnostic_blocker, require, passive_frame_progress

DEVICE = "A7D1BB81883C0092"
ROOT = Path(__file__).resolve().parents[1]/"artifacts/air56_passive_logic_1506"
CHANNELS = list(range(8))


def observe():
    code = ("import urllib.request;print(urllib.request.build_opener(urllib.request.ProxyHandler({}))"
            ".open('http://127.0.0.1:8080/api/status',timeout=6).read().decode())")
    response = json.loads(subprocess.check_output(
        ['adb','-s',io.UNO_SERIAL,'exec-out','python3 -c '+shlex.quote(code)],timeout=9))
    require(response.get("ok") is True,"No telemetry")
    return response["data"]


def save(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data,file,indent=2,ensure_ascii=False)


def summarize(path):
    raw = path.read_bytes()
    signature,version,kind,initial,start,end,count = struct.unpack_from("<8sIIIddQ",raw)
    require((signature,version,kind)==(b"<SALEAE>",0,0) and initial in (0,1)
            and len(raw)==44+8*count and end>start, path.name)
    first = [x[0] for x in struct.iter_unpack("<d",raw[44:44+min(count,12)*8])]
    return dict(initial=initial,final=initial^(count&1),edges=count,first_s=first,
                duration_s=end-start,sha256=hashlib.sha256(raw).hexdigest())


def capture(manager, rate, seconds):
    ports=board_ports()
    folder=ROOT/datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    folder.mkdir(parents=True)
    before=observe()
    save(folder/"before.json",before)
    service_status(before)
    require(not diagnostic_blocker(before) and before["bp_vdc"]<=2, "Unexpected initial status")
    print(folder,flush=True)
    with manager.start_capture(device_id=DEVICE,
        device_configuration=automation.LogicDeviceConfiguration(
            enabled_digital_channels=CHANNELS,digital_sample_rate=rate,glitch_filters=[]),
        capture_configuration=automation.CaptureConfiguration(
            capture_mode=automation.TimedCaptureMode(duration_seconds=seconds))) as cap:
        cap.wait()
        cap.save_capture(str(folder/"logic.sal"))
        cap.export_raw_data_binary(directory=str(folder),digital_channels=CHANNELS)
    after=observe()
    save(folder/"after.json",after)
    channels=[summarize(folder/f"digital_{i}.bin") for i in CHANNELS]
    service_status(after)
    require(not diagnostic_blocker(after) and after["bp_vdc"]<=2, "Unexpected final status")
    result=dict(device=DEVICE,ports=ports,rate_hz=rate,requested_s=seconds,channels=channels,
                motor_commands=0,glitch_filters=[],mapping_confirmed=False,
                new_frames=passive_frame_progress(before,after),counter_saturated=after["mc_good"]==65535,
                reply_sequences=[before["mc_seq"],after["mc_seq"]],
                sd_reports=[d["mc_sd_live"]["level"] for d in (before,after)])
    save(folder/"result.json",result)
    print(rate,[(c["initial"],c["edges"],c["final"]) for c in channels],
          channels[0]["duration_s"],result["new_frames"],flush=True)
    return result


if __name__=="__main__":
    with automation.Manager.connect(port=10430,connect_timeout_seconds=4) as manager:
        devices=manager.get_devices(include_simulation_devices=False)
        require(len(devices)==1 and devices[0].device_id==DEVICE and not devices[0].is_simulation,
                "Unexpected analyzer")
        successful=[]
        for rate,seconds in ((12000000,5.0),(24000000,1.0),(16000000,3.0),(24000000,2.0)):
            try:
                successful.append(capture(manager,rate,seconds))
            except automation.errors.DeviceError as error:
                if "ReadTimeout" not in str(error):
                    raise
                print("ReadTimeout, no evidence for this interval",rate,flush=True)
            time.sleep(1)
        require(len(successful)>=2, "Insufficient complete captures")
