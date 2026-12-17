"""Use temporary files, no SSH, HTTP or device calls."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import air56_hmi_transaction as ui


@pytest.fixture
def bundle(tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    before = {name: ("before " + name).encode() for name in ui.FILES}
    after = {name: ("after " + name).encode() for name in ui.FILES}
    for name in before:
        (tmp_path / name).write_bytes(before[name])
    return tmp_path, before, after


def test_install_and_verified_backup(bundle):
    root, before, after = bundle
    states = []
    backup = ui.transaction(root, after, ui.hashes(before),
                            lambda: states.append(ui.snapshot(root)),
                            lambda: states.append(ui.snapshot(root)),
                            lambda: states.append(ui.snapshot(root)))
    assert states == [before, before, after, after]
    assert ui.snapshot(backup) == before
    assert ui.snapshot(root) == after


@pytest.mark.parametrize("stage", ["first", "partial", "restart", "verify"])
def test_failed_update_rolls_back(bundle, monkeypatch, stage):
    root, before, after = bundle
    real_replace = ui.replace_file
    restarts = []

    def replace(path, data):
        if data.startswith(b"after") and ((path.name == "style.css" and stage == "partial")
                                           or (path.name == "server.py" and stage == "first")):
            raise OSError("fixture: failed disk write")
        real_replace(path, data)

    def restart():
        restarts.append(ui.snapshot(root))
        if stage == "restart" and len(restarts) == 1:
            raise RuntimeError("fixture: restart")

    def verify():
        if stage == "verify":
            raise RuntimeError("fixture: wrong response")

    monkeypatch.setattr(ui, "replace_file", replace)
    with pytest.raises(RuntimeError, match="Prior files restored"):
        ui.transaction(root, after, ui.hashes(before), lambda: None, restart, verify)
    assert ui.snapshot(root) == before
    if stage != "first":
        assert restarts[-1] == before


def test_failed_second_check_leaves_all_files_untouched(bundle):
    root, before, after = bundle
    calls = iter([True, False])

    def guard():
        ui.require(next(calls), "state changed")

    with pytest.raises(RuntimeError, match="state changed"):
        ui.transaction(root, after, ui.hashes(before), guard, pytest.fail, pytest.fail)
    assert ui.snapshot(root) == before


def test_ui_update_rejects_powered_or_stale_snapshot():
    off = dict(
        fw_build=2026121503, mc_fw_build=2026121502, state="SAFE",
        state_code=0, pwm=0, run_id=0, hmi_hv_armed=0, hmi_local_stop_latched=0,
        estop=0, bp_status=9, mc_status=9, bp_fault=5, mc_fault=5,
        mc_diag_valid=1, mc_fault_live_mask_available=True, mc_fault_reason=8,
        mc_fault_current_mask=4, mc_fault_occurred_mask=4, mc_fault_motor_state=10,
        mc_fault_mask_scope="live_and_occurred", research_native_valid=1,
        research_native_caps=3, bp_softstart_ready=0, rpc_schema_version=3,
        mc_capabilities=1, bp_mcsdk_telemetry=1, hmi_vbus_hv_calibrated=1,
        bp_vbus_valid=1, bp_temp_valid=1, bp_temp_fault=0, precharge=0, pfc=0,
        brake=0, bp_ext=0, mc_transport_fault=0, bp_transport_fault=0,
        mc_bad_cnt=0, mc_bad_sequence=0, mc_bad_integrity=0, mc_uart_error_flags=0,
        mc_last_uart_error_flags=0, uno_tx_short_writes=0, foc_experiment_flags=1,
        mc_age_ms=10, bp_age_ms=10, mc_rsp_age_ms=10, bp_rsp_age_ms=10,
        bp_vbus_age_ms=10, bp_temp_age_ms=10, vdc=0.0, bp_vdc=0.0, bp_vbus_raw=0,
        bp_temp_c=24., bp_seq=1, mc_live_reply_sequence=1, mc_seq=1,
        mc_sd_live=dict(available=True, level="HIGH", break_irq_enabled=True, config_ok=True),
    )
    powered = dict(off, vdc=325.0, bp_vdc=325.0, bp_softstart_ready=1)
    with pytest.raises(RuntimeError):
        ui.idle(powered)
    assert ui.idle(off) == off
    for change in (dict(vdc=3), dict(pwm=True), dict(hmi_hv_armed=1), dict(mc_age_ms=300),
                   dict(mc_sd_live={}), dict(run_id=1), dict(hmi_local_stop_latched=1),
                   dict(mc_fw_build=2026121224), dict(bp_vbus_raw=30), dict(bp_temp_valid=0),
                   dict(foc_experiment_flags=5), dict(mc_fault_occurred_mask=0x404)):
        with pytest.raises(RuntimeError):
            ui.idle({**off, **change})
