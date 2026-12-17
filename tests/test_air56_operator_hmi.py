"""Exercise the bounded operator profiles using synthetic statuses and in-memory RPC."""
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from air56_operator_profile import air56_clear_available, air56_start_check
import prepare_air56_operator_hmi as operator
from web_hmi_command_guard_selftest import load_server_module


REPO = Path(__file__).resolve().parents[1]
SERVICE = REPO / "artifacts/air56_start_guard_service"


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    sealed = os.environ.get("AIR56_SEALED_TEST_BUNDLE")
    if not sealed:
        return load_server_module(SERVICE), (2026121511, 2026121512)
    root = tmp_path_factory.mktemp("operator")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(operator, "SEALED", Path(sealed))
        hashes = operator.prepare(root)
        assert hashes == operator.prepare(root)
        assert len(hashes) == 4
    return load_server_module(root), operator.PAIR


@pytest.fixture
def idle():
    return dict(
        link=True, fw_build=2026121503, mc_fw_build=2026121502, bp_fw_build=2026121502,
        state="SAFE", state_code=0, pwm=0, estop=0, run_id=0,
        vdc=325.0, bp_vdc=325.0, bp_vbus_raw=3250, bp_vbus_valid=1,
        bp_temp_valid=1, bp_temp_flags=0x9C, bp_temp_fault=0, bp_temp_c=24.0,
        bp_status=1, mc_status=1, bp_fault=0, mc_fault=0, bp_softstart_ready=1,
        bp_mcsdk_telemetry=1, bp_transport_fault=0, mc_transport_fault=0,
        bp_seq=42, mc_seq=42, mc_live_reply_sequence=42, mc_diag_valid=1,
        bp_age_ms=10, mc_age_ms=10, bp_rsp_age_ms=10, mc_rsp_age_ms=10,
        bp_vbus_age_ms=10, bp_temp_age_ms=10, mc_uart_error_flags=0,
        mc_fault_live_mask_available=True, mc_fault_mask_scope="live_and_occurred",
        mc_fault_current_mask=0, mc_fault_occurred_mask=0, mc_fault_reason=0,
        mc_fault_active_names=[], mc_fault_history_names=[],
        mc_bad=0, hmi_local_stop_latched=0, research_native_valid=1, research_native_caps=3,
        foc_timing_cases=64, foc_timing_fault=0, foc_experiment_flags=1,
        freq_cmd=5.0, algorithm_selected=1, algorithm_requested=1, algorithm_fault=0,
        mc_confirmed_algorithm="V/f", rpc_schema_version=3, mc_capabilities=1,
        hmi_hv_enabled=1, hmi_hv_armed=0,
    )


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
    assert air56_start_check(idle, 5, 1) == ""
    assert air56_start_check(dict(idle, **bad), 5, 1)


def test_clear_only_when_fault_has_ended(idle):
    retained = dict(idle, bp_status=9, mc_status=9, bp_fault=5, mc_fault=5,
                    mc_fault_motor_state=11, mc_fault_occurred_mask=4)
    assert air56_clear_available(retained)
    for bad in (dict(pwm=1), dict(mc_fault_current_mask=4), dict(mc_fault_motor_state=10),
                dict(mc_age_ms=300), dict(estop=1), dict(mc_transport_fault=1),
                dict(mc_diag_valid=0), dict(bp_temp_flags=0), dict(mc_fault_occurred_mask=0)):
        assert not air56_clear_available(dict(retained, **bad))


def build_app(web, idle, seconds, *, change=None, feedback=None, lost=False):
    web, (uno_id, nucleo_id) = web
    idle = dict(idle, fw_build=uno_id, mc_fw_build=nucleo_id, bp_fw_build=nucleo_id)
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


@pytest.mark.parametrize("uno_id,nucleo_id", [
    (2026121503, 2026121502), (2026121511, 2026121512),
    (2026121607, 2026121608), (2026121609, 2026121610),
])
def test_operator_browser_profile(idle, tmp_path, uno_id, nucleo_id):
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the browser-handler test")
    fixture = tmp_path / "synthetic-status.json"
    status = dict(idle, fw_build=uno_id, mc_fw_build=nucleo_id, bp_fw_build=nucleo_id)
    fixture.write_text(json.dumps(status), encoding="utf-8")
    subprocess.run(
        [node, str(REPO / "tests/air56_operator_ui.cjs"),
         str(REPO / "web_hmi/static/app.js"), str(fixture)],
        check=True,
    )
