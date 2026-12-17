"""Rebuild just the calibration-aware 1505/1506 web bundle without touching either board."""
from pathlib import Path
import json

from air56_break_adc_timeline import TIMING_PAIR as PAIR
from air56_release_guard import check_report
from prepare_air56_vf_shadow import once
from prepare_air56_scalar_ramp50 import ROOT, digest

BASE = ROOT/"artifacts/air56_timing_pair"
OUT = ROOT/"artifacts/air56_calibration_review"
ORIGINAL = (ROOT/"artifacts/live_bench_20261014/snapshot_stop_sync_hil_r1"/
            "vbus_recalibration_preparation/original_vbus_calibration.json")


def server(text):
    extension = Path(__file__).with_name("air56_calibration_reference.inc").read_text(encoding="utf-8")
    text = once(text, "class VbusCalibrationStore:", "class _VbusPointStore:")
    marker = "def _cmd_tokens(cmd: str)"
    text = once(text, marker, extension+"\n\n"+marker)
    text = once(text, '        snapshot["hmi_vbus_calibration_reason"] = calibration["reason"]',
                '''        snapshot["hmi_vbus_calibration_reason"] = calibration["reason"]
        snapshot["hmi_vbus_reference_accepted"] = int(calibration.get("reference_accepted", False))
        snapshot["hmi_vbus_reference_meter_vdc"] = calibration.get("reference_high_meter_vdc")
        snapshot["hmi_vbus_reference_mc_vdc"] = calibration.get("reference_high_mc_vdc")''')
    start = text.index("def vbus_capture_precheck(")
    end = text.index("def vbus_capture_summary(",start)
    function = once(text[start:end], '    if state != "SAFE" and state_code != STATE_CODES["SAFE"]:',
                   '''    if not _air56_bus_peer(data):
        return False, "unexpected measurement firmware or telemetry"
    if state != "SAFE" or state_code != STATE_CODES["SAFE"] or data.get("state_code") != 0:
        return False, "inconsistent SAFE state"
    if (data.get("pwm") != 0 or data.get("estop") != 0 or type(data.get("bp_status")) is not int
            or data["bp_status"] & 0x62 or data.get("mc_status") != data["bp_status"]):
        return False, "outputs not confirmed off"
    if any(type(data.get(k)) is not int or not 0 <= data[k] < 300
           for k in ("mc_age_ms","bp_age_ms","bp_vbus_age_ms","bp_temp_age_ms")):
        return False, "stale calibration telemetry"
    if data.get("mc_transport_fault") != 0 or data.get("bp_transport_fault") != 0:
        return False, "transport fault"
    if meter_vdc is not None and meter_vdc >= VBUS_CAL_HV_MIN_METER_V and (
        data.get("mc_diag_valid") != 1 or data.get("mc_fault_current_mask") != 0 or
        data.get("mc_fault_occurred_mask") != 0 or data.get("mc_fault_live_mask_available") is not True):
        return False, "working voltage check requires clean diagnostics"''')
    text = text[:start]+function+text[end:]
    text = once(text, "                safe, reason = vbus_capture_precheck(data, meter_vdc)",
                '''                safe, reason = vbus_capture_precheck(data, meter_vdc)
                seq = data.get("bp_seq")
                if (type(seq) is not int or not 0 <= seq < 256 or data.get("mc_live_reply_sequence") != seq
                        or (samples and not 0 < (seq - samples[-1]["bp_seq"]) % 256 < 128)):
                    safe, reason = False, "unchanged or inconsistent calibration sequence"''')
    compile(text, "server.py", "exec")
    return text


def javascript(text):
    text = once(text, '  hvArmBtn.classList.toggle("disarm", hvArmed);',
                '''  hvArmBtn.classList.toggle("disarm", hvArmed);
  hvArmBtn.disabled = !hvArmed && !isLv && data.hmi_vbus_hv_calibrated !== 1;''')
    marker = "    } else if (zeroCaptured && !highCaptured) {"
    return once(text, marker, '''    } else if (data.hmi_vbus_reference_accepted === 1 &&
               data.hmi_vbus_calibration_reason === "reference verified; operating voltage check pending") {
      vbusCalibrationState.textContent = "Исходная калибровка принята. Для этой пары нужна проверка рабочего напряжения. Пуск заблокирован.";
''' + marker)


def prepare(out=OUT):
    proof = json.loads((BASE/"pc_verification.json").read_bytes())
    check_report(proof, PAIR, BASE)
    files = {}
    for name in ("server.py", "static/app.js", "static/style.css", "static/index.html"):
        key = "web_hmi/"+name
        data = (BASE/key).read_bytes()
        edit = {"server.py":server,"static/app.js":javascript}.get(name)
        if edit:
            data = edit(data.decode("utf-8")).encode("utf-8")
        dst = out/key
        dst.parent.mkdir(exist_ok=True,parents=True)
        if not dst.exists():
            with dst.open("xb") as file:
                file.write(data)
        if dst.read_bytes() != data:
            raise RuntimeError(f"Different web bundle at {dst}")
        files[key] = digest(dst)
    return files


if __name__ == "__main__":
    print(json.dumps(prepare(),indent=2))
