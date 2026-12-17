"""Verify ADC timing and replay the recorded first overcurrent on the new ELF."""
import csv
import json
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm_const as arm

import verify_air56_scalar_ramp50 as scalar
import verify_air56_trip_history as history
from prepare_air56_regular_adc_slot import BASE, OUT, PAIR
from prepare_air56_scalar_ramp50 import ROOT, digest
from read_air56_lso_capture import AMP, decode_trip, page_data
from verify_air56_lso_timing_aspep import DWT, Firmware, TIM1

ELF = OUT/"image/ACIM-AIR56B2-LSO_FOC.elf"
RUN = BASE/"vf_new_inverter_5hz_20261212_193518_755482"
ADC1, ADC2 = 0x50000000, 0x50000100
TOP, TRIGGER, ADC_CLKS, ADC_RATIO = 5312, 5184, 60, 4
REGULAR = ADC_CLKS * ADC_RATIO


def regular_case(elf, entered, *, timer=True, queue_stuck=False, result_stuck=False,
                 first_trigger=TRIGGER, injected_ticks=76, observe=None, perturb=None):
    fw = Firmware(elf)
    fw.cpu.mem_map(ADC1, 0x1000)
    fw.put(TIM1 + 0x2c, TOP)
    fw.put(TIM1 + 0x40, first_trigger)
    fw.put(fw.sym["VbusRegConv_M1"], ADC1)
    elapsed = 0
    launches = []

    def clock(*_):
        nonlocal elapsed
        elapsed += 1
        epoch = (entered + elapsed) % (2 * TOP)
        down = epoch >= TOP
        count = 2 * TOP - epoch if down else epoch
        fw.put(DWT, (elapsed - 200) & 0xffffffff)  # exercise wraparound
        fw.put(TIM1, (1 | (16 if down else 0)) if timer else 0)
        fw.put(TIM1 + 0x24, count)
        queued = timer and (queue_stuck or epoch < first_trigger + injected_ticks)
        fw.put(ADC1 + 0x4c, 1 if queued else 0)
        fw.put(ADC2 + 0x4c, 1 if queued else 0)
        if perturb is not None:
            perturb(fw)
        if observe is not None:
            observe(epoch, fw.cpu.reg_read(arm.UC_ARM_REG_PRIMASK), bool(launches))
        if launches and not result_stuck and elapsed - launches[-1][0] >= REGULAR:
            fw.put(ADC1 + 8, 0)
            fw.put(ADC1 + 0x40, 51040)
            fw.put(ADC1, 4)  # EOC
        else:
            fw.put(ADC1, 0)  # model write-one-to-clear, not ordinary RAM

    def start(cpu, access, addr, size, value, arg):
        if value & 4:
            phase = (entered + elapsed) % (2 * TOP)
            launches.append((elapsed, phase, fw.get(ADC1+0x4c), fw.get(ADC2+0x4c)))

    fw.cpu.hook_add(UC_HOOK_CODE, clock)
    fw.cpu.hook_add(UC_HOOK_MEM_WRITE, start, begin=ADC1+8, end=ADC1+8)
    result = fw.call("RCM_ExecRegularConv", fw.sym["VbusRegConv_M1"])
    return result, launches, elapsed


def test_regular():
    old = BASE/"image"/ELF.name
    result, starts, _ = regular_case(old, TRIGGER - 130)
    assert result == 51040 and starts[0][1] < TRIGGER < starts[0][1] + REGULAR
    max_wait = 0
    covered = 0
    for trigger in (801, TRIGGER, TOP-5):
        for entered in (0, 770, TRIGGER-130, TOP-1, TOP, TOP+255, TOP+256,
                        TOP+500, 2*TOP-769, 2*TOP-768, 2*TOP-1):
            result, starts, cycles = regular_case(ELF, entered, first_trigger=trigger)
            assert result == 51040 and len(starts) == 1
            wait, phase, adc1queue, adc2queue = starts[0]
            assert not (adc1queue or adc2queue)
            assert TOP + 256 <= phase <= 2*TOP - 742
            assert phase > trigger + 76 and phase + REGULAR < 2*TOP
            max_wait = max(max_wait, wait)
            covered += 1
    assert regular_case(ELF, 10, timer=False)[0] == 51040
    code, starts, _ = regular_case(ELF, 0, queue_stuck=True)
    assert code == 65535 and not starts
    code, starts, cycles = regular_case(ELF, TOP, result_stuck=True)
    assert code == 65535 and len(starts) == 1 and cycles - starts[0][0] < 560
    return dict(compiled_phase_cases=covered, old_overlap=True, max_wait_ticks_in_fixture=max_wait,
                queue_timeout=True, result_timeout=True)


def check_safety_timeout():
    for failed in ("VbusRegConv_M1","TempRegConv_M1"):
        link=scalar.Bench(ELF,PAIR[1],caps=3)
        fw,s=link.fw,link.s
        fw.put(s["pwmcHandle"],s["PWM_Handle_M1"])
        fw.put(TIM1+0x44,fw.get(TIM1+0x44)|0x8000)
        calcs=[]

        def result(cpu,*_):
            conversion=cpu.reg_read(arm.UC_ARM_REG_R0)
            calcs.append(conversion)
            cpu.reg_write(arm.UC_ARM_REG_R0,65535 if conversion==s[failed] else 32768)
            cpu.reg_write(arm.UC_ARM_REG_PC,cpu.reg_read(arm.UC_ARM_REG_LR))

        where=s["RCM_ExecRegularConv"] & ~1
        fw.cpu.hook_add(UC_HOOK_CODE,result,begin=where,end=where)
        fw.call("TSK_SafetyTask_PWMOFF",0)
        assert calcs==[s["TempRegConv_M1"],s["VbusRegConv_M1"]]
        assert fw.call("MCI_GetCurrentFaults",link.mc) & 0x80
        assert not fw.get(TIM1+0x44) & 0x8000
    return True


def measured_trip():
    cap=RUN/"capture"
    receipt=json.loads((cap/"archive_receipt.json").read_text())
    assert receipt["native_confirmed"] and digest(cap/"capture_pages.zip")==receipt["archive_sha256"]
    epoch=receipt["start_ms"] & 0xffff
    raw=b"".join(page_data((cap/f"page_{i}.bin").read_bytes(),i,epoch)[1] for i in (257,258))
    trip=decode_trip(raw,receipt["start_ms"])
    with (cap/"adc_trip_history.csv").open(newline="") as stream:
        rows=list(csv.DictReader(stream))
    before,last=rows[-2:]
    dt=(int(last["cycles"])-int(before["cycles"]))/170e6
    delta=[(int(last[k])-int(before[k]))//16 for k in ("adc1","adc2")]
    assert trip["jdr1"] == tuple(int(last[k]) for k in ("adc1","adc2"))
    assert before["sector"]==last["sector"]=="1"
    ccr=list(trip["timer_at_fault_handler"]["ccr"])
    edge_gap=(ccr[3]-max(ccr[:3]))/170
    m=json.loads((BASE/"AIR56B2_profile.json").read_text())["motor"]
    lm=1.5*m["Lms"]
    transient_inductance=lm+m["Lls"]-lm*lm/(lm+m["Llr"])
    change=float(last["iu_A"])-float(before["iu_A"])
    voltage=transient_inductance*change/dt
    analysis=dict(trip=trip, sample_interval_us=dt*1e6, delta_raw_lsb=delta,
                  delta_input_mV=[x*3300/4096 for x in delta], nearest_pwm_compare_us=edge_gap,
                  nominal_transient_L_H=transient_inductance, nominal_inductive_V=voltage,
                  phase_u_A_before=float(before["iu_A"]), phase_u_A_trip=float(last["iu_A"]),
                  v_adc1_effective_offset=trip["jdr1"][0] + trip["phase_counts"][1],
                  attribution="Normal phase-current dynamics are inconsistent with the observed step; its exact physical origin is undetermined.")
    (OUT/"analysis.json").write_text(json.dumps(analysis,indent=2)+"\n")
    return analysis


def main():
    analysis=measured_trip()
    regular=test_regular()
    regular["timeout_disables_pwm"]=check_safety_timeout()
    scalar.ELF,scalar.OUT,scalar.PAIR=ELF,OUT,PAIR
    history.ELF,history.OUT,history.PAIR,history.BENCH=ELF,OUT,PAIR,OUT
    replay=history.replay_bench_trip(effective_v_offset=True)
    assert replay["outputs_off"] and replay["fault"]==64
    scalar.interlocks()
    scalar.ramp(5,5000)
    scalar.ramp(50,22000)
    assert scalar.web_admission()
    history.archive.ELF,history.archive.PAIR=ELF,PAIR
    with tempfile.TemporaryDirectory() as folder:
        history.archive.test_archive(Path(folder))
    steps, lso=Firmware(ELF).off_dwt_fixture()
    stack=history.nested(OUT,PAIR)
    assert len(steps)==len(lso)==64 and stack["margin"]>0 and not stack["tick_stores"]
    for name in ("Inc/air56_st_lso_limits.h","Src/stm32g4xx_mc_it.c","Inc/current_adc_window_plan.h"):
        assert digest(BASE/name)==digest(OUT/name),name
    saved=json.loads((BASE/"preserved_inputs_sha256.json").read_text())
    for path in RUN.rglob("*"):
        if path.is_file():
            saved[path.relative_to(ROOT).as_posix()]=digest(path)
    for name,value in saved.items():
        assert digest(ROOT/name)==value,name
    (OUT/"preserved_inputs_sha256.json").write_text(json.dumps(saved,indent=2)+"\n")
    report=dict(passed=True,pair=PAIR,DWT_limit=4000,ADC_age_limit_us=2000,current_limit_A=1.35,
                hardware_commands=0,hardware_DWT_measured=False,regular=regular,recorded_trip_replay=replay,
                emulated_cases=len(steps),fast_instruction_max=max(steps),nested=stack,
                preserved_files=len(saved),analysis_sha256=digest(OUT/"analysis.json"),
                images_sha256={f.name:digest(f) for f in (OUT/"image").iterdir()},
                web_hmi_sha256=digest(OUT/"web_hmi/server.py"))
    (OUT/"verification.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps({k:report[k] for k in ("pair","regular","recorded_trip_replay","emulated_cases","preserved_files")}))


if __name__=="__main__":
    main()
