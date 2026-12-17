"""Reproduce the interrupt preemption and verify the sealed ADC epoch build."""
import json
import re
import subprocess
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn import arm_const as arm

import verify_air56_scalar_ramp50 as scalar
import verify_air56_trip_history as history
import verify_air56_regular_adc_slot as regular
from prepare_air56_adc_epoch import BASE, OUT, PAIR
from prepare_air56_regular_adc_slot import PAIR as BASE_PAIR
from prepare_air56_scalar_ramp50 import ROOT, builder, digest
from read_air56_lso_capture import decode_adc_pair, decode_trip, page_data
from verify_air56_lso_timing_aspep import DWT, END, Firmware, TIM1

ELF = OUT/"image/ACIM-AIR56B2-LSO_FOC.elf"
OLD = BASE/"image"/ELF.name
ADC1,ADC2=0x50000000,0x50000100
TIM_IRQ="TIM1_UP_TIM16_IRQHandler"
HF="TSK_HighFrequencyTask"


def fixture(elf, pair):
    history.adc.startup.NEW=pair
    link,_,_=history.adc.startup.startup_fixture(elf,algorithm=1,caps=3)
    fw,s=link.fw,link.s
    fw.cpu.mem_map(ADC1,0x1000)
    fw.put(s["pwmcHandle"],s["PWM_Handle_M1"])
    fw.put(s["PWM_Handle_M1"]+122,4,"B")
    fw.put(s["air56_adc_stamp"],fw.get(DWT))
    for adc in (ADC1,ADC2):
        fw.put(adc,0x40)
        fw.put(adc+0x80,33000)
    return link


def preempt_after_validation(elf,pair):
    link=fixture(elf,pair)
    fw,s=link.fw,link.s
    cpu=fw.cpu
    if "air56_adc_frame_busy" in s:
        # Find the interrupt boundary shared by both builds: the first
        # instruction after the validated handler unmasks IRQs.
        binary=builder.release.BIN/"arm-none-eabi-objdump.exe"
        asm=subprocess.check_output([binary,"--disassemble=ADC1_2_IRQHandler",elf],text=True)
        match=re.search(r"^\s*([0-9a-f]+):\s+[0-9a-f]{4}\s+[0-9a-f]{4}\s+msr\s+PRIMASK,",asm,re.M|re.I)
        assert match,asm
        boundary=int(match.group(1),16)+4
    else:
        boundary=s[HF]&~1
    def pause(cpu,*_):
        cpu.emu_stop()
    hook=cpu.hook_add(UC_HOOK_CODE,pause,begin=boundary,end=boundary)
    try:
        fw.call("ADC1_2_IRQHandler")
    except AssertionError:
        assert cpu.reg_read(arm.UC_ARM_REG_PC)==boundary
    else:
        raise AssertionError("ADC interrupt did not reach the preemption point")
    cpu.hook_del(hook)
    context=cpu.context_save()
    # ADC ISR writes one-to-clear bits. Emulate the resulting hardware state.
    fw.put(ADC1,0)
    fw.put(ADC2,0)
    fw.put(TIM1+0x10,1)
    old_sp=s["_estack"]
    s["_estack"]-=512
    fw.call(TIM_IRQ)
    s["_estack"]=old_sp
    queued=[fw.get(unit+0x4c) for unit in (ADC1,ADC2)]
    running=bool(fw.get(TIM1+0x44)&0x8000)
    if elf==ELF:
        assert queued==[0,0] and not running and fw.get(link.trace+28)==1
        info=decode_adc_pair(bytes(cpu.mem_read(s["air56_adc_pair"],32)),fw.get(link.trace+12))
        assert info["origin"]=="next_timer_update"
        cpu.context_restore(context)
        blocked=[]
        entry=s[HF]&~1
        cpu.hook_add(UC_HOOK_CODE,lambda *_:blocked.append(True),begin=entry,end=entry)
        cpu.emu_start(boundary|1,END,count=20000)
        assert cpu.reg_read(arm.UC_ARM_REG_PC)==END and not blocked
        assert not fw.get(s["air56_adc_frame_busy"],"B")
        return dict(queued=queued,pwm=running,diagnostic=info)
    assert all(queued) and running,(queued,running)
    return dict(queued=queued,pwm=running)


def pending_queue():
    cases=[]
    for adc in (ADC1,ADC2):
        link=fixture(ELF,PAIR)
        fw=link.fw
        fw.put(ADC1,0)
        fw.put(ADC2,0)
        fw.put(adc+0x4c,0x147)
        fw.call(TIM_IRQ)
        assert not fw.get(TIM1+0x44)&0x8000 and fw.get(link.trace+28)==1
        assert fw.get(adc+0x4c)==0x147 and fw.get((ADC2 if adc==ADC1 else ADC1)+0x4c)==0
        cases.append("ADC1" if adc==ADC1 else "ADC2")
    link=fixture(OLD,BASE_PAIR)
    fw=link.fw
    fw.put(ADC1,0)
    fw.put(ADC2,0)
    fw.put(ADC2+0x4c,0x147)
    fw.call(TIM_IRQ)
    assert fw.get(TIM1+0x44)&0x8000 and fw.get(ADC2+0x4c)!=0x147
    return cases


def main():
    result=dict(old=preempt_after_validation(OLD,BASE_PAIR),new=preempt_after_validation(ELF,PAIR),
                unfinished_queues_stopped=pending_queue())
    scalar.ELF,scalar.OUT,scalar.PAIR=ELF,OUT,PAIR
    history.ELF,history.OUT,history.PAIR=ELF,OUT,PAIR
    regular.ELF,regular.PAIR=ELF,PAIR
    latest = max(BASE.glob("vf_50hz_*"), key=lambda item:item.name)/"capture"
    archive_receipt=json.loads((latest/"archive_receipt.json").read_text())
    assert archive_receipt["native_confirmed"]
    assert digest(latest/"capture_pages.zip")==archive_receipt["archive_sha256"]
    epoch=archive_receipt["start_ms"]
    trip=decode_trip(b"".join(page_data((latest/f"page_{i}.bin").read_bytes(),i,epoch&0xffff)[1]
                              for i in (257,258)),epoch)
    (OUT/"analysis.json").write_text(json.dumps({"trip":trip},indent=2)+"\n")
    history.BENCH=OUT
    result["latest_current_trip_replay"]=history.replay_bench_trip(effective_v_offset=True)
    assert regular.check_safety_timeout()
    scalar.interlocks()
    scalar.ramp(5,5000)
    scalar.ramp(50,22000)
    assert scalar.web_admission()
    steps,lso=Firmware(ELF).off_dwt_fixture()
    assert len(steps)==len(lso)==64
    stack=history.nested(OUT,PAIR)
    assert stack["margin"]>0 and not stack["tick_stores"]
    assert digest(BASE/"Inc/air56_st_lso_limits.h")==digest(OUT/"Inc/air56_st_lso_limits.h")
    history.archive.ELF,history.archive.PAIR=ELF,PAIR
    with tempfile.TemporaryDirectory() as folder:
        history.archive.test_archive(Path(folder))
    saved=json.loads((BASE/"preserved_inputs_sha256.json").read_text())
    for pattern in ("vf_50hz_*","vf_repeat_5hz_*"):
        for folder in BASE.glob(pattern):
            for path in folder.rglob("*"):
                if path.is_file():saved[path.relative_to(ROOT).as_posix()]=digest(path)
    for name,value in saved.items():assert digest(ROOT/name)==value,name
    (OUT/"preserved_inputs_sha256.json").write_text(json.dumps(saved,indent=2)+"\n")
    report=dict(passed=True,pair=PAIR,DWT_limit=4000,ADC_age_limit_us=2000,current_limit_A=1.35,
                hardware_commands=0,hardware_DWT_measured=False,emulated_cases=len(steps),
                fast_instruction_max=max(steps),preserved_files=len(saved),nested=stack,race_replay=result,
                images_sha256={f.name:digest(f) for f in (OUT/"image").iterdir()},
                web_hmi_sha256=digest(OUT/"web_hmi/server.py"))
    (OUT/"verification.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(result))


if __name__=="__main__":
    main()
