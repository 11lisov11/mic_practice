import csv
import json

import pytest

from load_bench.observe import record_air_run
from load_bench.simulation import Clock


def air_state(pwm, *, run_id=7, age_ms=10, currents=None):
    return dict(fw_build=10, mc_fw_build=11, pwm=pwm, run_id=run_id,
                run_start_ms=80, mc_age_ms=age_ms, mc_current_age_ms=9,
                mc_current_telemetry_valid=int(currents is not None),
                mc_current_rms_a=currents, mc_fault_current_mask=0,
                configured_load_condition="unloaded")


class BenchReader:
    def __init__(self, rows):
        self.rows = iter(rows)

    def status(self):
        return next(self.rows)


def read_angle():
    return dict(angle_deg=90., single_turn_counts=32768, rpm=100., alarm=0)


def test_observation_waits_and_pairs_one_air_run(tmp_path):
    clk = Clock()
    bench = BenchReader([air_state(0), air_state(1, currents=[.1,.2,.3]), air_state(0)])
    target = tmp_path / "capture"
    result = record_air_run(bench, read_angle, target, clock=clk.now, sleep=clk.sleep)
    assert result["completed"] and result["end_reason"] == "air_pwm_off"
    assert result["samples"] == 1 and result["air_run"] == (7,80)
    with (target / "samples.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [row["kind"] for row in rows] == ["waiting", "run", "stopped"]
    assert rows[0]["air_i_u_rms_A"] == ""
    assert [float(rows[1][f"air_i_{phase}_rms_A"]) for phase in "uvw"] == [.1,.2,.3]
    assert float(rows[1]["t3d_angle_deg"]) == 90.


@pytest.mark.parametrize("next_status,reason", [
    (air_state(1, run_id=8), "different run"),
    (air_state(1, age_ms=301), "stale"),
])
def test_observation_preserves_samples_on_stream_change(tmp_path, next_status, reason):
    clk = Clock()
    bench = BenchReader([air_state(1), next_status])
    target = tmp_path / "capture"
    result = record_air_run(bench, read_angle, target, clock=clk.now, sleep=clk.sleep)
    assert result["end_reason"] == "read_failed" and reason in result["error"]
    assert result["samples"] == 1 and not result["completed"]
    assert len((target / "samples.jsonl").read_text().splitlines()) == 1
    status = json.loads((target / "manifest.json").read_text())
    assert status["status_commands_only"] is True
