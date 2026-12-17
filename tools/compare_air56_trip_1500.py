"""PC-only threshold experiment. No installer, external I/O or retained executable."""
import json
from pathlib import Path
import shutil
import subprocess as sp
from tempfile import TemporaryDirectory
from prepare_air56_adc_window import OUT as SOURCE, ELF, PAIR, digest, files
from verify_air56_adc_window import replay, replay_inputs, TIM1
from air56_release_guard import require

OUT=SOURCE.parent/"air56_trip_1500_pc"
NAME="Inc/air56_st_lso_limits.h"
AMP=3.30/(65536*.040*2.1)


def link_candidate(work):
    gcc,=Path("C:/ST/STM32CubeIDE_2.2.0/STM32CubeIDE/plugins").glob("*gnu-tools-for-stm32.14.3*/tools/bin/arm-none-eabi-gcc.exe")
    debug=SOURCE/"STM32CubeIDE/Debug"
    log=(SOURCE/"build_make.log").read_text().splitlines()
    opts=log[0].split()[2:]
    opts=opts[:opts.index("-MMD")]+["--specs=nano.specs","-mfpu=fpv4-sp-d16","-mfloat-abi=hard","-mthumb"]
    obj=work/"mc_tasks.o"
    # Force the candidate header before any include relative to the stock files.
    sp.run([gcc,*opts,"-include",OUT/NAME,SOURCE/"Src/mc_tasks.c","-o",obj],cwd=debug,check=True)
    objs=(debug/"objects.list").read_text()
    old='"./Application/User/mc_tasks.o"'
    require(objs.count(old)==1,"object inventory")
    (work/"objects.list").write_text(objs.replace(old,'"'+obj.as_posix()+'"'))
    candidate=work/"analysis.elf"
    sp.run([gcc,"-o",candidate,"@"+str(work/"objects.list"),"-mcpu=cortex-m4",
            "-T"+str(SOURCE/"STM32CubeIDE/STM32G431RBTX_FLASH.ld"),"--specs=nosys.specs",
            "-Wl,--gc-sections","-static","--specs=nano.specs","-mfpu=fpv4-sp-d16",
            "-mfloat-abi=hard","-mthumb","-Wl,--start-group","-lc","-lm","-Wl,--end-group"],
           cwd=debug,check=True)
    return candidate


def evaluate(elf, change, limit):
    link,rows,deliver=replay_inputs(elf,PAIR)
    fw=link.fw
    require(len(rows)==16,"history")
    for idx,r in enumerate(rows):
        if idx==15:
            r=dict(r,adc1=r["adc1"]-16*change,adc2=r["adc2"]-16*change)
        deliver(r)
        if idx<15:
            require(fw.get(TIM1+0x44)&0x8000,"early stop")
    v=983+16*change
    w=1476+16*change
    u=-v-w
    sq=4*(u*u+u*v+v*v)
    expected=abs(u)>limit or sq>3*limit*limit
    fault=fw.get(link.trace+28)
    off=not bool(fw.get(TIM1+0x44)&0x8000)
    require(fault==(64 if expected else 0) and off==expected,"ARM cutoff mismatch")
    return dict(synthetic=change!=0,delta_each_adc_code=-change,phase_A=[i*AMP for i in (u,v,w)],
                vector_A=(sq/3)**.5*AMP,phase_trip=abs(u)>limit,vector_trip=sq>3*limit*limit,
                fault=fault,outputs_disabled_in_model=off)


if __name__=="__main__":
    require(__debug__ and files(SOURCE)==json.loads((SOURCE/"prebuild.json").read_bytes()),"1608 source")
    require(digest(ELF)=="eb553eca977e3cbd6703ad7f3e7ff6adf0156195b9d7b6396039916b7ddf9d86","1608 image")
    require(digest(SOURCE/NAME)=="b6e198a833d52ba39f4bf614337716e279bda22b73cbc7dcdb1068b0668db068","1608 limits")
    candidate=OUT/NAME
    candidate.parent.mkdir(exist_ok=True,parents=True)
    content=(SOURCE/NAME).read_text().replace("AIR56_LSO_CURRENT_TRIP = 2252","AIR56_LSO_CURRENT_TRIP = 2502")
    content="/* Offline comparison only. Not a service release. */\n"+content
    if not candidate.exists():
        candidate.write_text(content)
    require(candidate.read_text()==content and int(1.50/AMP)==2502,"candidate threshold")
    require(replay(ELF,PAIR)["trip_at"]==16,"original replay")
    with TemporaryDirectory() as tmp:
        alt=link_candidate(Path(tmp))
        result=dict(pc_only=True,installed=False,original_sha256=digest(ELF),candidate_header=digest(candidate),
                    recorded_frame=16,recorded_tail_after_trip=0,
                    original=dict(limit_A=2252*AMP,rows=[evaluate(ELF,0,2252)]),
                    candidate=dict(limit_A=2502*AMP,rows=[evaluate(alt,i,2502) for i in (0,1,2)]))
    (OUT/"comparison.json").write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
