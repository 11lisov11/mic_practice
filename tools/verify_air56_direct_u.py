"""Verify the diagnostic pair selection without moving the PWM sampling trigger."""
import csv
import json
import tempfile
from pathlib import Path
from unicorn import UC_HOOK_CODE

import verify_air56_scalar_ramp50 as scalar
import verify_air56_trip_history as history
from prepare_air56_direct_u import BASE, OUT, PAIR
from prepare_air56_scalar_ramp50 import ROOT, digest
from read_air56_lso_capture import decode_trip
from verify_air56_lso_adc_window import legal_window
from verify_air56_lso_timing_aspep import Firmware, TIM1

ELF = OUT/"image/ACIM-AIR56B2-LSO_FOC.elf"
RUN = BASE/"vf_50hz_20261212_205844_681679"


def captured_windows():
    fw=Firmware(ELF)
    pwm=fw.sym["PWM_Handle_M1"]
    fw.cpu.mem_map(0x50000000,0x1000)
    used=0
    with (RUN/"capture/adc_trip_history.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            phase=tuple(int(row[f"ccr_{name}"]) for name in "uvw")
            trig=int(row["ccr_sample"])
            for i,value in enumerate(phase):
                fw.put(pwm+80+2*i,value,"H")
            fw.put(pwm+161,1,"B")
            assert fw.call("R3_2_SetADCSampPointSectX",pwm)==0
            assert fw.words(TIM1+0x34,4)==(*phase,trig)
            assert fw.get(pwm+122,"B")==4 and fw.get(pwm+161,"B")==0
            fw.put(0x5000004c,0)
            fw.put(0x5000014c,0)
            fw.call("R3_2_TIMx_UP_IRQHandler",pwm)
            assert [(fw.get(adc+0x4c)>>9)&31 for adc in (0x50000000,0x50000100)]==[1,7]
            phase_counts=(int(row["ia"]),int(row["ib"]))
            for address,counts in zip((0x50000080,0x50000180),phase_counts):
                fw.put(address,33000-counts)
            fw.put(pwm+0x88,33000)
            fw.put(pwm+0x8c,33000)
            addr=fw.sym["_estack"]-0x100
            fw.call("R3_2_GetPhaseCurrents",pwm,addr)
            assert tuple(fw.get(addr+2*i,"h") for i in range(2))==phase_counts
            used+=1
    assert used==16
    return used


def fallback_and_voltage():
    old=Firmware(BASE/"image"/ELF.name)
    new=Firmware(ELF)
    active=0
    for magnitude in (4500,6800,11000,15000,19500,23500,25886):
        for angle in range(0,65536,128):
            results=[]
            for fw,pref in ((old,0),(new,1)):
                pwm=fw.sym["PWM_Handle_M1"]
                fw.put(fw.sym["air56_scalar_bias"],1,"B")
                fw.put(pwm+161,pref,"B")
                vector=fw.call("MCM_Rev_Park_Generic",magnitude<<16,angle)
                assert fw.call("PWMC_SetPhaseVoltage",pwm,vector)==0
                window=fw.words(TIM1+0x34,4)
                sector=fw.get(pwm+122,"B")
                assert legal_window(window[:3],window[3],sector)
                results.append((window,sector))
            (before,old_sector),(after,new_sector)=results
            assert before==after
            can_switch=legal_window(after[:3],after[3],4)
            assert new_sector==(4 if can_switch else old_sector)
            active+=can_switch
    assert 0<active<3584
    return dict(pwm_cases=3584,direct_u=active,original_pair_when_unavailable=3584-active)


def production_route():
    adc=history.adc
    adc.startup.NEW=PAIR
    for frequency, is_long, sector in ((5000,False,0),(9999,True,0),(10000,True,4)):
        link,_,_=adc.startup.startup_fixture(ELF,algorithm=1,caps=3)
        fw,s=link.fw,link.s
        pwm=s["PWM_Handle_M1"]
        fw.cpu.mem_map(0x50000000,0x1000)
        fw.put(s["pwmcHandle"],pwm)
        def switch_on(cpu,address,size,_):
            fw.put(TIM1+0x44,fw.get(TIM1+0x44)|0x8000)
            link.stub(cpu,address,size,"PWM register fixture")
        entry=s["R3_2_SwitchOnPWM"]&~1
        fw.cpu.hook_add(UC_HOOK_CODE,switch_on,begin=entry,end=entry)
        fw.put(link.mc+25,16,"B")
        fw.call("TSK_MediumFrequencyTaskM1")
        assert fw.get(link.mc+25,"B")==4
        fw.put(s["air56_long_scalar"],is_long,"B")
        fw.put(s["air56_vf_millihz"],frequency,"H")
        fw.put(s["air56_vf_voltage"],0,"h")
        fw.put(pwm+0x7a,0,"B")
        for off in (0x88,0x8c,0x90,0xa4):fw.put(pwm+off,33000)
        fw.put(0x50000080,33000)
        fw.put(0x50000180,33000)
        fw.call("TSK_HighFrequencyTask")
        assert fw.get(pwm+0x7a,"B")==sector
        assert fw.get(TIM1+0x44)&0x8000
    return True


def direct_overcurrent():
    adc=history.adc
    link,_,_=adc.startup.startup_fixture(ELF,algorithm=1,caps=3)
    fw,s=link.fw,link.s
    pwm=s["PWM_Handle_M1"]
    fw.cpu.mem_map(0x50000000,0x1000)
    fw.put(s["pwmcHandle"],pwm)
    fw.put(pwm+0x7a,4,"B")
    for off in (0x88,0x8c,0x90,0xa4):fw.put(pwm+off,33000)
    for unit,raw in ((0x50000000,30648),(0x50000100,33800)):
        fw.put(unit+0x80,raw)
        fw.put(unit,0x40)
    fw.call("ADC1_2_IRQHandler")
    assert not fw.get(TIM1+0x44)&0x8000 and fw.get(link.trace+28)==64
    return decode_trip(bytes(fw.cpu.mem_read(s["air56_trip_record"],64)),fw.get(link.trace+12))


def main():
    scalar.ELF,scalar.OUT,scalar.PAIR=ELF,OUT,PAIR
    history.ELF,history.OUT,history.PAIR=ELF,OUT,PAIR
    checks=fallback_and_voltage()
    checks.update(captured_direct_u_windows=captured_windows(),production_route=production_route(),
                  direct_overcurrent=direct_overcurrent())
    scalar.interlocks()
    scalar.ramp(5,5000)
    scalar.ramp(50,22000)
    assert scalar.web_admission()
    steps,lso=Firmware(ELF).off_dwt_fixture()
    stack=history.nested(OUT,PAIR)
    assert len(steps)==len(lso)==64 and stack["margin"]>0 and not stack["tick_stores"]
    for name in ("Inc/air56_st_lso_limits.h","Src/stm32g4xx_mc_it.c","Inc/current_adc_window_plan.h",
                 "Src/regular_conversion_manager.c","Src/main.c"):
        assert digest(BASE/name)==digest(OUT/name),name
    history.archive.ELF,history.archive.PAIR=ELF,PAIR
    with tempfile.TemporaryDirectory() as folder:
        history.archive.test_archive(Path(folder))
    saved=json.loads((BASE/"preserved_inputs_sha256.json").read_text())
    for session in (RUN, BASE/"vf_repeat_5hz_20261212_202844_569332"):
        for path in session.rglob("*"):
            if path.is_file():
                saved[path.relative_to(ROOT).as_posix()]=digest(path)
    for name,value in saved.items():assert digest(ROOT/name)==value,name
    (OUT/"preserved_inputs_sha256.json").write_text(json.dumps(saved,indent=2)+"\n")
    report=dict(passed=True,pair=PAIR,DWT_limit=4000,ADC_age_limit_us=2000,current_limit_A=1.35,
                hardware_commands=0,hardware_DWT_measured=False,emulated_cases=len(steps),
                fast_instruction_max=max(steps),nested=stack,preserved_files=len(saved),checks=checks,
                images_sha256={f.name:digest(f) for f in (OUT/"image").iterdir()},
                web_hmi_sha256=digest(OUT/"web_hmi/server.py"))
    (OUT/"verification.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(checks))


if __name__=="__main__":
    main()
