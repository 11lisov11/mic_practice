"""Replay a captured idle status against an in-memory RPC. Never opens a board."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from air56_operator_profile import air56_clear_available, air56_start_check
from prepare_air56_operator_hmi import SEALED, prepare
from web_hmi_command_guard_selftest import load_server_module


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    root = tmp_path_factory.mktemp("operator")
    hashes = prepare(root)
    assert hashes == prepare(root)
    assert len(hashes) == 4
    return load_server_module(root)


@pytest.fixture
def idle():
    path = SEALED / "passive_status_20261215_195515/status0.json"
    status = json.loads(path.read_text(encoding="utf-8"))
    assert status["pwm"] == status["run_id"] == 0
    return dict(status, freq_cmd=5.0)


@pytest.mark.parametrize("bad", [
    dict(bp_seq=256), dict(bp_seq=None), dict(mc_live_reply_sequence=-1),
    dict(mc_age_ms=300), dict(bp_age_ms=300), dict(mc_diag_valid=0),
    dict(foc_experiment_flags=5), dict(foc_timing_fault=1), dict(algorithm_requested=2),
    dict(mc_fw_build=2026121224), dict(bp_temp_flags=0), dict(bp_status=9),
    dict(hmi_local_stop_latched=1), dict(bp_fault=5), dict(mc_fault_occurred_mask=4),
    dict(mc_transport_fault=1), dict(research_native_valid=0), dict(pwm=1),
    dict(state="VF_RUN"), dict(run_id=None), dict(mc_uart_error_flags=8)
])
def test_invalid_profile(idle, bad):
    assert air56_start_check(dict(idle, **bad), 5, 1)


def test_clear_only_when_fault_has_ended():
    retained = json.loads((SEALED/"clear_vf_194236/before_0.json").read_text())
    assert air56_clear_available(retained)
    for bad in (dict(pwm=1), dict(mc_fault_current_mask=4), dict(mc_fault_motor_state=10),
                dict(mc_age_ms=300), dict(estop=1), dict(mc_transport_fault=1),
                dict(mc_diag_valid=0), dict(bp_temp_flags=0), dict(mc_fault_occurred_mask=0)):
        assert not air56_clear_available(dict(retained, **bad))


def build_app(web, idle, seconds, *, change=None, feedback=None, lost=False):
    commands = []
    frames = iter([idle, dict(idle, **(change or {})), {
        **idle, "state":"VF_RUN", "state_code":web.STATE_CODES["VF_RUN"], "pwm":1,
        "bp_status":0x63, "mc_status":0x63,
        "run_id":idle["run_id"]+1, "run_start_ms":123456, "run_limit_ms":seconds*1000,
        "run_reason":0, **(feedback or {})}])

    def call(command):
        commands.append(command)
        if lost and command == "START":
            return False, "lost acknowledgement"
        return True, ""

    rpc = SimpleNamespace(cmd=call, get=lambda: (True, next(frames), ""))
    arm = web.HvArmState(web.HvArmConfig(enabled=True))
    app = web.AppState(rpc, SimpleNamespace(add=lambda msg: None), 60, hv_arm=arm,
        command_guard=web.CommandGuardConfig(arm.cfg.max_vdc, local_bench_gate=True),
        vbus_calibration=SimpleNamespace(is_valid=lambda frame: True))
    ok, problem = arm.arm(arm.cfg.confirm, idle)
    assert ok, problem
    app.stop_sequence = lambda emergency=False: commands.append("ESTOP" if emergency else "STOP")
    return app, commands


@pytest.mark.parametrize("algorithm,hz,seconds", [(1,5,5),(2,5,5),(1,50,22)])
def test_exact_bounded_run(web, idle, algorithm, hz, seconds):
    idle.update(freq_cmd=hz, algorithm_requested=algorithm, algorithm_selected=algorithm,
                mc_confirmed_algorithm={1:"V/f",2:"FOC"}[algorithm])
    app, commands = build_app(web, idle, seconds)
    ok, problem, _ = app.start_sequence(runlimit_sec=seconds, expected_algorithm=algorithm)
    assert ok, problem
    assert f"SET RUNLIMIT {seconds}.000" in commands
    assert commands[-1] == "START" and commands.count("START") == 1


@pytest.mark.parametrize("seconds", [None,True,0,4.9,15,22, float("nan")])
def test_unsupported_timer_sends_nothing(web, idle, seconds):
    app, commands = build_app(web, idle, 5)
    assert not app.start_sequence(runlimit_sec=seconds)[0]
    assert not commands


@pytest.mark.parametrize("change", [dict(bp_fault=2), dict(algorithm_selected=2),
                                    dict(run_id=1), dict(freq_cmd=50), dict(mc_age_ms=300)])
def test_final_recheck_prevents_start(web, idle, change):
    app, commands = build_app(web, idle, 5, change=change)
    assert not app.start_sequence(runlimit_sec=5)[0]
    assert "START" not in commands and commands[-1] == "STOP"


def test_stop_pending_during_setup(web, idle):
    app, commands = build_app(web, idle, 5)
    app._stop_requested.set()
    assert not app.start_sequence(runlimit_sec=5)[0]
    assert "START" not in commands


@pytest.mark.parametrize("error", [dict(lost=True), dict(feedback={"run_id":0}),
                                   dict(feedback={"run_limit_ms":15000}),
                                   dict(feedback={"mc_diag_valid":0})])
def test_ambiguous_start_never_retried(web, idle, error):
    app, commands = build_app(web, idle, 5, **error)
    assert not app.start_sequence(runlimit_sec=5)[0]
    assert commands.count("START") == 1 and commands[-1] == "ESTOP"
