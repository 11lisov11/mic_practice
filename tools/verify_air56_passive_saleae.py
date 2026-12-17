"""Passive OFF measurement for the AIR56 1608 service release. No motor commands."""
from datetime import datetime
import hashlib

from air56_passive_logic_1506 import (automation, board_ports, DEVICE, CHANNELS,
    observe, save, summarize, diagnostic_blocker, require, passive_frame_progress)
from prepare_air56_adc_window import OUT, PAIR

LABELS = ["UH", "UL", "VH", "VL", "WH", "WL", "SD", None]
EXPECTED = [0, 0, 0, 0, 0, 0, 1]


def off():
    state = observe()
    require((state["fw_build"], state["mc_fw_build"]) == PAIR and state["bp_fw_build"] == PAIR[1]
            and state["pwm"] == state["hmi_hv_armed"] == state["hmi_hv_started"] == state["run_id"] == 0
            and state["state"] == "SAFE" and state["bp_vbus_valid"] == 1
            and 0 <= state["bp_vdc"] <= 2 and 0 <= state["bp_vbus_age_ms"] < 300
            and not diagnostic_blocker(state), "OFF with fresh telemetry required")
    return state


def measure(manager, target, rate, seconds):
    target.mkdir()
    before = off()
    save(target/"before.json", before)
    with manager.start_capture(device_id=DEVICE, device_configuration=automation.LogicDeviceConfiguration(
            enabled_digital_channels=CHANNELS, digital_sample_rate=rate, glitch_filters=[]),
            capture_configuration=automation.CaptureConfiguration(
                capture_mode=automation.TimedCaptureMode(duration_seconds=seconds))) as cap:
        cap.wait()
        cap.save_capture(str(target/"logic.sal"))
        cap.export_raw_data_binary(directory=str(target), digital_channels=CHANNELS)
    after = off()
    save(target/"after.json", after)
    channels = [summarize(target/f"digital_{i}.bin") for i in CHANNELS]
    stable = all(c["initial"] == level and c["edges"] == 0 for c,level in zip(channels,EXPECTED))
    complete = (CHANNELS == list(range(8)) and len(channels) == 8
                and all(c["duration_s"] >= seconds*.98 for c in channels))
    frames = passive_frame_progress(before,after)
    clean = before["linux_boot_id"] == after["linux_boot_id"] and all(
        d["mc_fault_current_mask"] == d["mc_fault_occurred_mask"] == 4
        and d["mc_sd_live"]["break_irq_enabled"] and d["mc_sd_live"]["level"] == "HIGH"
        and d["mc_sd_live"]["config_ok"] for d in (before,after))
    result = dict(pair=PAIR, labels=LABELS, device=DEVICE, channels=channels, rate_hz=rate,
                  requested_s=seconds, new_frames=frames, glitch_filters=[], motor_commands=0,
                  capture_sha256=hashlib.sha256((target/"logic.sal").read_bytes()).hexdigest(),
                  complete=complete, stable=stable, clean=clean, passed=complete and stable and clean)
    save(target/"result.json", result)
    print(rate,channels[0]["duration_s"],[(c["initial"],c["edges"]) for c in channels],frames,flush=True)
    require(result["passed"], "Review SD, PWM, history and capture duration")
    return result


def main():
    print(board_ports(),flush=True)
    folder=OUT.parent/"air56_passive_logic_1608"/datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    folder.mkdir(parents=True)
    print(folder,flush=True)
    with automation.Manager.connect(port=10430,connect_timeout_seconds=4) as manager:
        devices=manager.get_devices(include_simulation_devices=False)
        require(len(devices)==1 and devices[0].device_id==DEVICE and not devices[0].is_simulation,
                "Unexpected analyzer")
        results=[measure(manager,folder/str(rate),rate,3) for rate in (12000000,16000000)]
    save(folder/"summary.json",dict(passed=True,captures=results))


if __name__=="__main__":
    main()
