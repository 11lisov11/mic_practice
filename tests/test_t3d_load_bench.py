"""Behavioral tests for torque direction, faults, protocol and independent lease."""
import copy
import csv
import json
from pathlib import Path
import struct

import pytest

from load_bench.control import (Interlock, Limits, LoadControl, PROFILES,
    bench_problem, expected_parameters, parameter_mismatches, readiness, requested_load)
from load_bench.protocol import (ProtocolError,Rtu,crc16,frame,i16,i32,parse_reply,
    read_encoder,read_request,torque_request)
from load_bench.runner import supervise,run_live,check_running_sample
from load_bench.ramp_plan import build_stages, write_plan
from load_bench.simulation import (Clock,EmulatedDrive,EmulatedWatchdog,
    EmulatedBench,export_csv,fixture_config,simulate)
from load_bench.watchdog import Watchdog,parse_line,wire_line

ROOT=Path(__file__).resolve().parents[1]


def test_absolute_encoder_reads_feedback_low_word_first_and_signed_speed():
    class EncoderRegisters:
        def read(self, function, start, count):
            assert (function, start, count) == (4, 0x0014, 8)
            return [32768, 1, 0, 0, 0, 0, 0, (-124) & 0xFFFF]

    reading = read_encoder(EncoderRegisters(), 17)
    assert reading == dict(
        single_turn_counts=98304, counts_per_turn=131072,
        angle_deg=270.0, rpm=-12.4, alarm=0,
    )


def test_absolute_encoder_rejects_out_of_range_instead_of_wrapping():
    class InvalidEncoderRegisters:
        def read(self, function, start, count):
            return [0, 2, 0, 0, 0, 0, 0, 0]

    with pytest.raises(ProtocolError, match="17-bit range"):
        read_encoder(InvalidEncoderRegisters(), 17)


def test_ramp_plan_checks_the_pulse_rate_and_writes_one_move_per_stage(tmp_path):
    settings = dict(rpm_limit=3000, pulse_limit_hz=100000, pulses_per_rev=131072,
                    pulses_per_mm=1024, axis_max_mm_min=1280,
                    acceleration_mm_s2=10, hold_s=2)
    with pytest.raises(ValueError, match="controller limit"):
        build_stages([50], **settings)
    with pytest.raises(ValueError, match="configured X speed"):
        build_stages([20], **settings)
    with pytest.raises(ValueError, match="strictly increasing"):
        build_stages([5, 5], **settings)

    stages = build_stages([5, 10], **settings)
    folder = tmp_path / "ramp"
    write_plan(folder, stages)
    assert [stage["feed_mm_min"] for stage in stages] == [640, 1280]
    for stage in stages:
        lines = (folder / stage["file"]).read_text().splitlines()
        assert lines[:5] == ["G21", "G91", "M09", "M08", "G04 P500"]
        assert len([line for line in lines if line.startswith("G01 ")]) == 1
        assert lines[-3:] == ["G04 P500", "M09", "G90"]


@pytest.fixture
def config():
    return json.loads((ROOT/"load_bench/config.template.json").read_text())


def test_joint_csv_contains_measured_fields_and_their_read_windows(config, tmp_path):
    folder = tmp_path / "joint"
    result = simulate(config, "step", folder)
    with export_csv(folder).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert result["completed"] and rows
    assert rows[-1]["servo_command_percent"] == "0"
    assert all(float(row["servo_command_percent"]) <= 0 for row in rows)
    assert len({row["encoder_single_turn_counts"] for row in rows}) > 1
    for row in rows:
        assert 0.0 <= float(row["encoder_angle_deg"]) < 360.0
        assert [float(row[f"air_i_{phase}_rms_A"]) for phase in "uvw"] == [.2, .2, .2]
        assert (float(row["encoder_read_start_monotonic"]) <=
                float(row["encoder_read_end_monotonic"]) <=
                float(row["air_status_read_start_monotonic"]))
        assert not row["shaft_torque_ground_truth_Nm"]


def test_independent_standard_crc_vectors():
    assert crc16(b"123456789")==0x4B37
    assert frame(bytes.fromhex("01030000000a")).hex()=="01030000000ac5cd"


@pytest.mark.parametrize("unit,fn,start,count",[(0,3,0,1),(33,4,0,1),(1,4,0,9),(1,6,0,1),(1,3,65535,2)])
def test_broadcast_and_unbounded_reads_are_rejected(unit,fn,start,count):
    with pytest.raises(ValueError):read_request(unit,fn,start,count)


def test_signed_percent_and_decimal_parameter_address():
    request=torque_request(1,-7,25)
    assert request[:6]==bytes.fromhex("01060091fff9")
    assert i16(0xfff9)==-7
    assert i32(0xffff,0xffff)==-1
    assert parse_reply(request,request)==[]
    with pytest.raises(ValueError):torque_request(1,26,25)


def test_reply_crc_identity_length_echo_and_exceptions():
    request=read_request(1,4,0,1)
    assert parse_reply(request,frame(bytes.fromhex("010402fff9")))==[65529]
    for reply in [frame(bytes.fromhex("0204020001")),frame(bytes.fromhex("0103020001")),
                  frame(bytes.fromhex("01040400010002")),b"\x01\x04\x02\x00\x01\x00\x00",
                  frame(bytes.fromhex("018402"))]:
        with pytest.raises(ProtocolError):parse_reply(request,reply)
    with pytest.raises(ProtocolError):
        parse_reply(torque_request(1,-7,25),torque_request(1,-6,25))


@pytest.mark.parametrize("rpm",[80,150,350,-80,-150,-350])
def test_torque_always_opposes_rotation_and_obeys_limits(rpm):
    limits=Limits(max_power_w=2)
    controller=LoadControl(limits)
    for _ in range(4):
        command=controller.update(.2,rpm,.5)
        torque=command*limits.rated_torque_nm/100
        assert torque*rpm<=0
        assert abs(torque)<=limits.max_torque_nm
        assert abs(torque*rpm*3.141592653589793/30)<=limits.max_power_w+1e-12


def test_slew_and_integer_rounding_never_raise_requested_torque():
    c=LoadControl()
    first=c.update(.12,200,.5)
    assert abs(first)*1.27/100<=.06
    second=c.update(.12,200,.5)
    assert abs(second)*1.27/100<=abs(first)*1.27/100+.06
    assert c.update(0,200,.5)==0


@pytest.mark.parametrize("fault",["nan","overspeed","stall","reverse","gap","energy","nis","motoring","torque"])
def test_fault_latches_and_cannot_recover_by_next_good_sample(fault):
    c=LoadControl();c.update(.12,200,.5)
    args=dict(requested_nm=.12,rpm=200,dt=.5)
    if fault=="nan":args["rpm"]=float("nan")
    elif fault=="overspeed":args["rpm"]=351
    elif fault=="stall":args["rpm"]=0
    elif fault=="reverse":args["rpm"]=-200
    elif fault=="gap":args["dt"]=.8
    elif fault=="energy":c.energy_j=15
    elif fault=="nis":args["nis"]=25
    elif fault=="motoring":args["measured_torque_percent"]=3
    elif fault=="torque":args["measured_torque_percent"]=-28
    with pytest.raises(Interlock):c.update(**args)
    with pytest.raises(Interlock,match="latched"):c.update(0,200,.5)


def test_no_standstill_torque_and_zero_tails():
    c=LoadControl()
    assert c.update(.12,0,.5)==0
    for profile in PROFILES:
        values=[requested_load(profile,t,Limits()) for t in [0,.5,1,1.5,2,2.5,3,3.5]]
        assert min(values)>=0 and max(values)<=.12
        assert values[:2]==[0,0] and values[-2:]==[0,0]
        assert values==[requested_load(profile,t,Limits()) for t in [0,.5,1,1.5,2,2.5,3,3.5]]
        if profile=="prbs":assert set(values[2:6]) <= {.03,.12}


def test_template_is_not_a_motor_start_qualification(config,monkeypatch,tmp_path):
    assert len(readiness(config))>=10
    monkeypatch.setattr("load_bench.runner.open_identified_serial",lambda *a:pytest.fail("Must not open a port"))
    with pytest.raises(Interlock,match="No ports opened"):run_live(config,"step",tmp_path/"run")
    good=fixture_config(config)
    assert readiness(good)==[]
    with pytest.raises(Interlock,match="Simulation"):run_live(good,"step",tmp_path/"run2")
    good["qualification"]["validated_regen_energy_j"]=20
    # Stock I/O does not guarantee a bounded dropout time; continuous thermal
    # capability, not a fictitious finite fault-energy allowance, is required.
    good["qualification"]["regen_power_rating_is_continuous"]=False
    assert "regen_power_rating_is_continuous" in readiness(good)


def test_live_unloaded_air_is_rejected_before_usb_and_torque(config, monkeypatch, tmp_path):
    qualified = fixture_config(config)
    qualified.pop("fixture_only")
    bench = EmulatedBench(qualified)
    status = bench.status() | {"configured_load_condition": "unloaded"}

    class ReadOnlyAir:
        def status(self):
            return status

    monkeypatch.setattr("load_bench.runner.BenchHttp", lambda *args: ReadOnlyAir())
    monkeypatch.setattr("load_bench.red_board.RedBoard", lambda *args, **kwargs: pytest.fail("HID opened"))
    monkeypatch.setattr("load_bench.runner.open_identified_serial", lambda *args: pytest.fail("Serial opened"))
    with pytest.raises(Interlock, match="unloaded operation only"):
        run_live(qualified, "step", tmp_path / "run")
    assert not (tmp_path / "run").exists()


def test_parameter_recipe_preserves_external_enable_and_zero_permit(config):
    p=expected_parameters(config)
    assert p[4]==2 and p[26]==1 and p[98]==0
    assert p[101]==p[102]==-8
    assert [p[k] for k in range(120,125)]==[0]*5
    s={str(k):v for k,v in p.items()}
    assert parameter_mismatches(s,config)=={}
    s["98"]=1
    assert "98" in parameter_mismatches(s,config)


def test_fresh_native_run_and_faults_are_mandatory(config):
    c=fixture_config(config);s=EmulatedBench(c).status()
    assert bench_problem(s,c["expected_firmware_pair"]) is None
    for field,value in [("mc_age_ms",300),("estop",1),("mc_current_frozen",1),
                        ("pwm",0),("run_id",None),("freq_cmd",5.1),("mc_fault_occurred_mask",4)]:
        bad=dict(s);bad[field]=value
        assert bench_problem(bad,c["expected_firmware_pair"])
    assert bench_problem(s,c["expected_firmware_pair"],(43,1234))=="air_run_changed"


@pytest.mark.parametrize("profile",PROFILES)
def test_end_to_end_real_rtu_codec_with_synthetic_controller(profile,config,tmp_path):
    folder=tmp_path/profile
    result=simulate(config,profile,folder)
    assert result["completed"] and result["simulation"]
    assert not result["hardware_validated"]
    assert result["commands_to_air_start"]==0
    assert all(r["acknowledged"] for r in result["stop_results"].values())
    trace=json.loads((folder/"rtu_trace.json").read_text())
    writes=[bytes.fromhex(x["request"]) for x in trace if x["request"][2:4]=="06"]
    assert writes and all(w[2:4]==b"\x00\x91" for w in writes)
    assert writes[-1][4:6]==b"\x00\x00"
    assert all((int.from_bytes(w[4:6],"big") in (0,) or int.from_bytes(w[4:6],"big")>=65511) for w in writes)
    if profile!="zero":assert result["nonzero_commands"]>0


@pytest.mark.parametrize("fault",["crc","alarm","AIR_fault","cancel","CZERO_wire","wrong_echo"])
def test_runtime_failures_take_all_stop_paths(config,tmp_path,fault):
    cfg=fixture_config(config);clock=Clock();drive=EmulatedDrive(cfg,clock)
    rtu=Rtu(drive,clock=clock.now,sleep=clock.sleep)
    wd=EmulatedWatchdog(drive);bench=EmulatedBench(cfg)
    count=[0]
    original=bench.status
    def status():
        count[0]+=1
        if count[0]==4:
            if fault=="crc":drive.corrupt_next=True
            elif fault=="alarm":drive.alarm=2
            elif fault=="AIR_fault":bench.fault={"mc_fault_current_mask":4}
            elif fault=="CZERO_wire":drive.force_czero=True
            elif fault=="wrong_echo":drive.bad_echo_nonzero=True
        return original()
    bench.status=status
    with pytest.raises((Interlock,ProtocolError)):
        supervise(rtu,wd,bench,cfg,"step",tmp_path/fault,clock=clock.now,sleep=clock.sleep,
                  cancel=lambda:fault=="cancel" and count[0]>=4,simulation=True)
    manifest=json.loads((tmp_path/fault/"manifest.json").read_text())
    assert not manifest["completed"]
    assert bench.stops==1 and not drive.permit and drive.parameters[145]==0
    assert manifest["stop_results"]["AIR_stop"]["acknowledged"]


def test_watchdog_frame_is_checked_and_not_any_serial_text():
    for kind in ("Q","ACK","OK","OFF"):
        assert parse_line(wire_line(f"{kind} 0000002A"))==(kind,42)
    for line in (b"Q 0000002A 0000\n",b"HB 42\n",b"OK 2a\n",b"x"*65):
        with pytest.raises(ValueError):parse_line(line)


@pytest.mark.parametrize("field,bad", [
    ("mc_diag_valid", 0), ("research_native_valid", 0), ("bp_fault", 2),
    ("mc_transport_fault", 1), ("hmi_local_stop_latched", 1), ("mc_uart_error_flags", 4),
    ("mc_current_rms_a", [0.2, float("nan"), 0.2]), ("mc_current_zero_ready", True),
    ("nis", 25), ("nis", -1), ("rpm_est", float("inf")),
    ("configured_load_condition", "unloaded"), ("mc_fault_live_mask_available", False),
])
@pytest.mark.parametrize("during", [False, True])
def test_bad_live_sample_cannot_renew(config, tmp_path, field, bad, during):
    cfg = fixture_config(config)
    clock = Clock()
    drive = EmulatedDrive(cfg, clock)
    rtu = Rtu(drive, clock=clock.now, sleep=clock.sleep)
    permit = EmulatedWatchdog(drive)
    bench = EmulatedBench(cfg)
    original = bench.status
    before = 3 if during else 0

    def status():
        return dict(original(), **{field: bad}) if permit.counter >= before else original()

    bench.status = status
    with pytest.raises(Interlock):
        supervise(rtu, permit, bench, cfg, "step", tmp_path/"trial",
                  clock=clock.now, sleep=clock.sleep, simulation=True)
    assert permit.counter == before
    assert not drive.permit and drive.parameters[145] == 0 and bench.stops == 1


def test_required_flags_must_be_present(config):
    cfg = fixture_config(config)
    sample = EmulatedBench(cfg).status()
    for key in ("mc_diag_valid", "bp_fault", "mc_transport_fault", "hmi_local_stop_latched",
                "mc_uart_error_flags", "research_native_valid", "nis"):
        with pytest.raises(Interlock):
            check_running_sample({k:v for k,v in sample.items() if k != key}, {}, cfg)
    cfg["expected_firmware_pair"] = [2026121503, 2026121502]
    assert "unloaded_profile_only" in readiness(cfg)


def test_stop_inside_torque_write_never_renews(config, tmp_path):
    cfg = fixture_config(config)
    clock = Clock()
    drive = EmulatedDrive(cfg, clock)
    rtu = Rtu(drive, clock=clock.now, sleep=clock.sleep)
    permit = EmulatedWatchdog(drive)
    bench = EmulatedBench(cfg)
    original = rtu.torque
    cancelled = []

    def torque(percent, cap):
        result = original(percent, cap)
        if percent:
            cancelled.append(permit.counter)
        return result

    rtu.torque = torque
    with pytest.raises(Interlock, match="operator_stop"):
        supervise(rtu, permit, bench, cfg, "step", tmp_path/"trial", cancel=lambda: bool(cancelled),
                  clock=clock.now, sleep=clock.sleep, simulation=True)
    assert cancelled == [permit.counter]
    assert not drive.permit and drive.parameters[145] == 0 and bench.stops == 1
    record = json.loads((tmp_path/"trial"/"manifest.json").read_text())
    assert record["nonzero_commands"] == 1 and not record["completed"]
    assert all(v["acknowledged"] for v in record["stop_results"].values())


def test_wait_is_interruptible_and_failed_stop_is_reported(config, tmp_path):
    cfg = fixture_config(config)
    clock = Clock()
    drive = EmulatedDrive(cfg, clock)
    rtu = Rtu(drive, clock=clock.now, sleep=clock.sleep)
    permit = EmulatedWatchdog(drive)
    bench = EmulatedBench(cfg)
    def fail():
        raise TimeoutError("no permit acknowledgement")
    permit.disarm = fail
    with pytest.raises(Interlock, match="operator_stop"):
        supervise(rtu, permit, bench, cfg, "step", tmp_path/"trial", wait_cancel=lambda t: t > 0,
                  clock=clock.now, sleep=lambda t: pytest.fail("uninterruptible sleep"), simulation=True)
    record = json.loads((tmp_path/"trial"/"manifest.json").read_text())
    assert not record["stop_results"]["watchdog_disarm"]["acknowledged"]
    assert record["stop_results"]["zero_torque_readback"]["acknowledged"]
    assert record["stop_results"]["AIR_stop"]["acknowledged"]


@pytest.mark.parametrize("fault",[None,"partial_write","no_ack","bad_crc"])
def test_watchdog_stop_requires_acknowledged_low_output(fault):
    clock=Clock()
    class Stream:
        def reset_input_buffer(self):pass
        def write(self,data):
            assert data==b"STOP\n"
            return 0 if fault=="partial_write" else len(data)
        def readline(self,n):
            clock.sleep(.15)
            if fault=="no_ack":return wire_line("Q 0000002A")
            if fault=="bad_crc":return b"OFF 00000000 0000\n"
            return wire_line("OFF 00000000")
    wd=Watchdog(Stream(),clock=clock.now)
    if fault:
        with pytest.raises((RuntimeError,ValueError)):wd.disarm()
    else:wd.disarm()
