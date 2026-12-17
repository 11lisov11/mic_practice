"""Offline analysis of 2338 and Cortex-M4 tests of the startup PWM candidate."""
import json
import math
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor, as_completed

import verify_air56_bootstrap as boot
import verify_air56_lso_adc_window as adc
import verify_air56_vf_comparison as vf
import verify_air56_start_pairs as pair_tests
from prepare_air56_start_clamp import BASE, NEW, OLD, OUT, ROOT, RUN, digest
from read_air56_lso_capture import (
    AMP, HEADER, ROW, decode, decode_axis_sample, decode_field_fault, decode_start_pairs, page_data,
)
from verify_air56_adc_zero import polarize
from read_air56_lso_capture import decode_start_common_mode
from verify_air56_lso_step_window import page
from verify_air56_lso_timing_aspep import Firmware, TIM1
from verify_air56_st_lso_reference import BIN, NAME

CAP = RUN / "capture"
ELF = OUT / "image" / (NAME + ".elf")
HALF = adc.TIMER_HALF


def archive():
    epoch, header = page_data((CAP/"page_000.bin").read_bytes(), 0)
    def page(n):
        return page_data((CAP/f"page_{n:03}.bin").read_bytes(), n, epoch)[1]
    raw = (CAP/"capture.bin").read_bytes()
    meta, rows = decode(raw)
    assert digest(CAP/"capture.bin") == "55d774a97b1de940d72f070f1bef22778694002c904654ec1eb00e2a7d5e74cd"
    assert header + b"".join(page(i) for i in range(1,(len(rows)+1)//2+1))[:len(rows)*ROW.size] == raw
    _, start, end, _, reason, _, fault, _ = HEADER.unpack(header)
    assert (epoch, end-start, reason, fault) == (start & 65535,412,4,16)
    uv, vw = [decode_axis_sample(page(i),start) for i in (268,269)]
    pairs = decode_start_pairs(page(271),start)
    assert pairs["complete_windows"] == 200 and pairs["rejected_windows"] == 0 and pairs["plateau_windows"] == 140
    assert uv["programmed_ccr"] == vw["programmed_ccr"] == [2656,2420,2892,5184]
    assert all(frame["moe"] and frame["six_outputs_enabled"] for frame in (uv,vw))
    packets = [json.loads(line) for line in (RUN/"trial_events.jsonl").read_text(encoding="utf8").splitlines()]
    live = [x["data"] for x in packets if x["event"]=="observed" and x["data"]["pwm"]]
    assert live and all(x["mc_phase_valid"] == 0 for x in live)
    bus = live[0]["bp_vdc"]
    profile = json.loads((BASE/"AIR56B2_profile.json").read_text())
    rs = profile["motor"]["Rs"]
    ccr = uv["programmed_ccr"]
    line = bus*(ccr[2]-ccr[1])/HALF
    vd = line/math.sqrt(3)
    dtg = uv["bdtr"] & 255
    assert dtg < 128 and uv["bdtr"] == vw["bdtr"]
    dead_us = dtg * 2 / 170  # TIM1 CKD=DIV2, 170 MHz
    drop = bus*dead_us*.016  # continuous, opposite phase currents at 16 kHz
    direct = pairs["plateau_direct_id_A"]
    measured_frames = dict(uv=uv, vw=vw, reconstructed_Id_A=(-uv["measured_A"]["U"]-2*uv["measured_A"]["V"])/math.sqrt(3),
                           direct_Id_next_period_A=(vw["measured_A"]["W"]-vw["measured_A"]["V"])/math.sqrt(3))
    exact = pair_tests.check_exact_frames(measured_frames)
    plant = adc.MotorParameters(rs,profile["motor"]["Rr"],profile["motor"]["Lls"],profile["applied"]["LM"],
                                profile["motor"]["inertia"]/1e6,profile["motor"]["friction"]/1e6,1,1.35,.01)
    traces = {}
    ticks = pairs["plateau_windows"] * 32
    for label,voltage in (("ideal",vd),("timer_deadtime_only",(line-2*drop)/math.sqrt(3))):
        state=adc.MotorState()
        total=0.
        for _ in range(ticks):
            state,i,_ = adc._step(plant,state,voltage,0.,0.,1/16000,True)
            total += i
        traces[label]=dict(mean_A=total/ticks,end_A=i,duration_s=ticks/16000)
    return dict(capture=meta, bus_V=bus, timer_ccr=ccr, pairs=pairs, measured_terminal_voltage_valid=False,
                exact_sample_replay=exact,open_loop_fixed_voltage_zero_initial_flux=traces,
                vd_counts=uv["previous_vd_counts"], vw_line_command_V=line, vd_command_V=vd,
                vd_from_firmware_scale_V=uv["previous_vd_counts"]*bus/(32767*math.sqrt(3)),
                ideal_steady_Id_A=vd/rs, rs_ohm=rs, requested_Id_A=843*AMP,
                winding_Vd_at_requested_Id_V=rs*843*AMP, dead_time_us=dead_us, dead_time_loss_per_pole_V=drop,
                steady_Id_after_timer_dead_time_only_A=(line-2*drop)/(math.sqrt(3)*rs),
                implied_total_line_loss_V_if_settled=line-math.sqrt(3)*rs*direct,
                implied_per_pole_loss_V_if_symmetric=(line-math.sqrt(3)*rs*direct)/2,
                raw_sample_Id_A=[(-uv["measured_A"]["U"]-2*uv["measured_A"]["V"])/math.sqrt(3),
                                 (vw["measured_A"]["W"]-vw["measured_A"]["V"])/math.sqrt(3)])


def pwm_tests():
    fw = Firmware(ELF)
    pwm = fw.sym["PWM_Handle_M1"]
    request = pwm+boot.member(ELF,"StartPairRequest")
    shift = pwm+boot.member(ELF,"StartClampEighths")
    cases = 0
    for duties in ((2656,2420,2892),(2656,2656,2656),(2995,2100,2650),(2400,2910,2610)):
        for want in (0,1,3):
            for n in range(9):
                for index,value in enumerate(duties):
                    fw.put(pwm+80+2*index,value,"H")
                fw.put(request,want,"B")
                fw.put(shift,n,"B")
                assert fw.call("R3_2_SetADCSampPointSectX",pwm)==0
                a,b,c,trig = fw.words(TIM1+0x34,4)
                offset = min(duties)*n//8 if want else 0
                assert (a,b,c) == tuple(x-offset for x in duties)
                assert adc.legal_window((a,b,c),trig,fw.get(pwm+boot.SECTOR,"B"))
                assert fw.get(shift,"B")==fw.get(request,"B")==0
                cases += 1
    return cases


def model(case):
    legacy = case.startswith("old_")
    adc.startup.NEW = OLD if legacy else NEW
    elf = BASE/"image"/ELF.name if legacy else ELF
    blocked = case.startswith("old_high_loss") or case in ("archive_rows","zero_feedback")
    sharp = case.endswith("_sharp")
    # These sensitivity tests document a downstream speed guard stop. It must
    # stay visible even if other cases pass the 5 s and speed criteria.
    expected_fault = 16 if blocked else 32 if sharp else 0
    duration = 500 if blocked else 5000
    log = {}
    transition = {"largest_common_shift_eighths":0,"rotor_fault":None}
    def observe(link,ms):
        if ms in (100,200,300,390):
            log[ms] = list(link.fw.words(TIM1+0x34,3))
        if not legacy:
            shift=link.fw.get(link.s["air56_start_clamp_eighths"],"B")
            transition["largest_common_shift_eighths"]=max(shift,transition["largest_common_shift_eighths"])
            if link.fw.get(link.mc+25,"B")==6:
                assert shift==0
    def frozen(link):
        if not legacy:
            start = link.fw.get(link.trace+12)
            capture = decode_start_common_mode(page(link,272,start),start)
            if case == "zero_feedback":
                assert capture["centered"]["windows"] and capture["clamped"]["windows"], capture
                assert capture["clamped_vw_ccr"] == [0,472], capture
            transition["common_mode_capture"] = capture
        if expected_fault==32:
            data=link.fw.cpu.mem_read(link.s["air56_first_field_fault"],32)
            transition["rotor_fault"]=decode_field_fault(data,link.fw.get(link.trace+12))
            assert transition["rotor_fault"]["reason"]=="rotor_rate"
    kwargs = {}
    physics = None
    if "high_loss" in case or "timer_loss" in case:
        # Separate the commutation loss from conduction drop. A leg held low
        # has no switching loss. Extra delay here is a sensitivity case only.
        switching_us = 2.60 if "high_loss" in case else 114*2/170
        sign_width = .004 if sharp else .035
        physics=dict(switching_us=switching_us, assumed_conduction_V=.75, sign_transition_A=sign_width,
                     averaged_period_substeps=8)
        def poles(duties,currents,bus):
            voltages = []
            for duty,current in zip(duties,currents):
                sign = max(-1.,min(1.,current/sign_width))
                ideal = bus*duty/HALF
                shift = bus*switching_us*.016 if 0<duty<HALF else 0.
                switched = max(0.,min(bus,ideal-sign*shift))
                voltages.append(switched-sign*.75)
            return voltages
        kwargs["inverter_poles"] = poles
    elif case == "archive_rows":
        _,rows=decode((CAP/"capture.bin").read_bytes())
        vectors=[(a*AMP,b*AMP,(-a-b)*AMP) for _,a,b,*_ in rows]
        kwargs["sample_currents"] = lambda t:vectors[min((t-1)//160,len(vectors)-1)]
    elif case == "zero_feedback":
        kwargs["sample_currents"] = lambda t:(0,0,0)
    result = adc.model_from_timer(elf,BASE if legacy else OUT,326,duration_ms=duration,
        expected_fault=expected_fault, expect_run=not blocked, startup_limit_V=26,
        observe_command=observe,output=frozen,prepare_feedback=polarize,use_adc_irq=True,caps=3,
        settled_from_s=3,report_speed_deviation=True,**kwargs)
    if not legacy and "high_loss" in case:
        assert transition["largest_common_shift_eighths"]==8 and result["first_run_ms"]<400
    if case=="nominal":
        assert transition["largest_common_shift_eighths"]==0 and result["speed_band_pass"]
    return dict(simulation=result, compare_snapshots=log, inverter_model=physics, **transition)


def main():
    ELF.parent.mkdir(exist_ok=True)
    shutil.copyfile(OUT/"STM32CubeIDE/Debug"/ELF.name,ELF)
    for fmt,ext in (("binary",".bin"),("ihex",".hex")):
        subprocess.run([str(BIN/"arm-none-eabi-objcopy"),"-O",fmt,ELF,ELF.with_suffix(ext)],check=True)
    shutil.copyfile(OUT/"build/uno/UNOQ_MOTOR.ino.elf-zsk.bin",ELF.parent/"UNOQ-LSO_CAPTURE.elf-zsk.bin")
    evidence = archive()
    models = {}
    with ProcessPoolExecutor(max_workers=6) as pool:
        jobs={pool.submit(model,name):name for name in ("nominal","timer_loss","old_high_loss",
             "candidate_high_loss","old_timer_loss_sharp","candidate_timer_loss_sharp",
             "old_high_loss_sharp","candidate_high_loss_sharp","archive_rows","zero_feedback")}
        cases=pwm_tests()
        dwt,_=Firmware(ELF).off_dwt_fixture()
        assert len(dwt)==64 and max(dwt)<4000
        event,before,zeros=boot.evidence()
        boot.NEW=NEW
        for bootstrap in (False,True):
            assert list(boot.replay(ELF,zeros,event,before,bootstrap))==list(event["phase_counts"])
        for future in as_completed(jobs):
            name=jobs[future]
            models[name]=future.result()
            print(name,models[name]["simulation"]["first_run_ms"],flush=True)
    vf.NEW,vf.ELF=NEW,ELF
    wire=vf.wire_checks()
    for name in ("air56_st_lso_limits.h","air56_lso_field_guard.h","air56_start_pairs.h","drive_parameters.h","air56_adc_pair.h"):
        assert digest(OUT/"Inc"/name)==digest(BASE/"Inc"/name)
    saved=json.loads((OUT/"preserved_inputs_sha256.json").read_text())
    for path,expected in saved.items():
        assert digest(ROOT/path)==expected,path
    report=dict(pair=NEW,recorded=evidence,pwm_register_cases=cases,models=models,wire=wire,
                archive_files_verified=len(saved),protection_trip_replayed=True,trip_A=1.35,
                dwt_emulator_cases=len(dwt),max_emulator_instructions=max(dwt),actual_board_DWT_pending=True,
                hardware_commands=0, hardware_root_cause_proven=False, approved_for_powered_run=False,
                images_sha256={p.name:digest(p) for p in ELF.parent.iterdir()})
    (OUT/"verification.json").write_text(json.dumps(report,indent=2),encoding="utf8")


if __name__=="__main__":
    main()
