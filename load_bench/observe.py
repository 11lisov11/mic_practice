"""Pair encoder readings with one AIR run without commanding either drive."""
from __future__ import annotations

from contextlib import contextmanager
import csv
import json
from pathlib import Path
import time

from .control import Interlock, number
from .protocol import Rtu, open_identified_serial, read_encoder
from .runner import BenchHttp, dump


@contextmanager
def encoder_reader(config):
    settings = config["modbus"]
    if not config.get("servo_usb", {}).get("port"):
        raise ValueError("COM-порт адаптера RS-485 для T3D не настроен")
    with open_identified_serial(config["servo_usb"], settings["baud"], settings["parity"], .12) as stream:
        rtu = Rtu(stream, settings["unit"], settings["baud"])
        bits = config.get("servo_encoder_bits", 17)
        yield lambda: read_encoder(rtu, bits)


def air_identity(status):
    pair = (status.get("fw_build"), status.get("mc_fw_build"))
    if any(type(build) is not int or build <= 0 for build in pair):
        raise Interlock("AIR firmware identity unavailable")
    age = status.get("mc_age_ms")
    if not number(age) or not 0 <= age < 300:
        raise Interlock("AIR controller telemetry is stale")
    if type(status.get("pwm")) is not int or status["pwm"] not in (0, 1):
        raise Interlock("AIR PWM state unavailable")
    return pair


def check_links(config):
    links = {}
    try:
        air = BenchHttp(config["bench_url"], timeout=1.).status()
        pair = air_identity(air)
        links["air"] = {
            "connected": True,
            "firmware_pair": pair,
            "configured_firmware_matches": list(pair) == config["expected_firmware_pair"],
            "load_condition": air.get("configured_load_condition"),
            "pwm": air["pwm"],
            "fault_mask": air.get("mc_fault_current_mask"),
        }
    except (OSError, RuntimeError, ValueError) as exc:
        links["air"] = dict(connected=False, error=str(exc))
    try:
        with encoder_reader(config) as read:
            links["t3d"] = dict(connected=True, encoder=read())
    except (OSError, RuntimeError, ValueError) as exc:
        links["t3d"] = dict(connected=False, error=str(exc))
    return links


def record_air_run(bench, read_encoder_sample, folder, *, wait_s=60., duration_s=60.,
                   interval_s=.1, clock=time.monotonic, sleep=time.sleep,
                   cancel=lambda: False, wait_cancel=None):
    """Wait for AIR PWM, record one run, and finish after PWM goes off."""
    for value, lower, upper in ((wait_s, .05, 300), (duration_s, .05, 600), (interval_s, .05, 1)):
        if not number(value) or not lower <= value <= upper:
            raise ValueError("Invalid observation duration or poll interval")

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    result = dict(mode="observe", completed=False, end_reason=None, samples=0,
                  firmware_pair=None, air_run=None, status_commands_only=True,
                  folder=str(folder))
    origin = clock()
    run_started = None
    try:
        with (folder / "samples.jsonl").open("x", encoding="utf-8") as raw, \
                (folder / "samples.csv").open("x", encoding="utf-8-sig", newline="") as table:
            writer = csv.writer(table)
            writer.writerow(("kind", "air_t_s", "t3d_t_s", "air_read_duration_s",
                             "t3d_read_duration_s", "run_id", "run_start_ms", "air_pwm",
                             "air_current_age_ms", "air_current_telemetry_valid",
                             "air_i_u_rms_A", "air_i_v_rms_A", "air_i_w_rms_A",
                             "air_fault_mask", "t3d_angle_deg", "t3d_encoder_counts",
                             "t3d_rpm", "t3d_alarm"))
            while True:
                if cancel():
                    result["end_reason"] = "operator_stop"
                    break
                start = clock()
                if run_started is None and start - origin >= wait_s:
                    result["end_reason"] = "air_start_timeout"
                    break
                if run_started is not None and start - run_started >= duration_s:
                    result.update(completed=True, end_reason="recording_duration")
                    break
                air = bench.status()
                air_end = clock()
                pair = air_identity(air)
                if result["firmware_pair"] is None:
                    result["firmware_pair"] = pair
                elif result["firmware_pair"] != pair:
                    raise Interlock("AIR firmware changed while recording")
                run = (air.get("run_id"), air.get("run_start_ms"))
                if air["pwm"]:
                    if any(type(value) is not int or not 0 <= value < 2**32 for value in run):
                        raise Interlock("AIR run ID unavailable")
                    if run_started is None:
                        run_started = air_end
                        result["air_run"] = run
                    elif run != result["air_run"]:
                        raise Interlock("AIR started a different run while recording")
                kind = "run" if air["pwm"] else ("waiting" if run_started is None else "stopped")
                t3d_start = clock()
                encoder = read_encoder_sample()
                t3d_end = clock()
                raw.write(json.dumps(dict(kind=kind, air=air, encoder=encoder,
                    air_read_start_s=start-origin, air_read_end_s=air_end-origin,
                    t3d_read_start_s=t3d_start-origin, t3d_read_end_s=t3d_end-origin),
                    allow_nan=False) + "\n")
                currents = air.get("mc_current_rms_a")
                if (air.get("mc_current_telemetry_valid") != 1
                        or not isinstance(currents, list) or len(currents) != 3
                        or not all(number(value) and value >= 0 for value in currents)):
                    currents = [None] * 3
                writer.writerow((kind, air_end-origin, t3d_end-origin, air_end-start,
                    t3d_end-t3d_start, *run, air["pwm"], air.get("mc_current_age_ms"),
                    air.get("mc_current_telemetry_valid"), *currents, air.get("mc_fault_current_mask"),
                    encoder["angle_deg"], encoder["single_turn_counts"], encoder["rpm"], encoder["alarm"]))
                raw.flush()
                table.flush()
                result["samples"] += int(kind == "run")
                if kind == "stopped":
                    result.update(completed=True, end_reason="air_pwm_off")
                    break
                delay = max(0., interval_s - (clock() - start))
                if wait_cancel is None:
                    sleep(delay)
                else:
                    wait_cancel(delay)
    except (OSError, RuntimeError, ValueError) as exc:
        result.update(end_reason="read_failed", error=str(exc))
    except KeyboardInterrupt:
        result["end_reason"] = "operator_stop"
        raise
    finally:
        dump(folder / "manifest.json", result)
    return result


def observe(config, folder, **options):
    with encoder_reader(config) as read:
        return record_air_run(BenchHttp(config["bench_url"], timeout=1.), read, folder, **options)
