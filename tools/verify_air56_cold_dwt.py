"""Run Cortex-M4 binaries on the PC. Instruction counts are not hardware timings."""
import json
import struct
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from unicorn import UC_HOOK_CODE
from unicorn import arm_const as arm
import verify_air56_off_dwt_irq as irq
import verify_air56_off_dwt_schedule as schedule
from verify_air56_lso_timing_aspep import Firmware, test_observer_replay, test_ccm_startup, TIM1
from verify_air56_lso_uno_capture import UnoExchange
from verify_air56_live_faults import load_server_module
from prepare_air56_cold_dwt import ELF, PRIOR_ELF, OUT, PAIR, digest, fingerprint


def profile(elf):
    fw = Firmware(elf)
    s = fw.sym
    rows, calls, feedback = [], [], []
    def end(cpu, *_):
        total, iteration, path = (cpu.reg_read(reg) for reg in
            (arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1, arm.UC_ARM_REG_R2))
        assert path == len(rows)%3+1 and iteration == (len(rows)//3)%8
        rows.append(total)
        # Compare actual synthetic feedback and the four timer compares after every path.
        foc = next(v for k,v in s.items() if k.startswith("foc."))
        timer = s['air56_test_tim'] if 'air56_test_tim' in s else s['air56_tim1_storage']
        feedback.append(bytes(cpu.mem_read(foc,36)) + bytes(cpu.mem_read(timer+0x34,16)))
    def clearing(cpu, *_):
        if fw.get(s['air56_dwt_irq_active'],'B'):
            calls.append((len(rows),cpu.reg_read(arm.UC_ARM_REG_R2)))
    for fn, callback in (('AIR56_DwtProbeEnd.constprop.0',end),('memset',clearing)):
        addr = s[fn] & ~1
        fw.cpu.hook_add(UC_HOOK_CODE,callback,begin=addr,end=addr)
    maxima, _ = fw.off_dwt_fixture()
    assert len(rows)==1536
    assert list(maxima)==[max(rows[i:i+24]) for i in range(0,len(rows),24)]
    return dict(instructions=rows, memset_calls=calls, max_by_path=[max(rows[i::3]) for i in range(3)],
                case60_first=rows[60*24]),feedback


def compare_field():
    # AAPCS hard-float: the three scalar floats occupy s0/s1/s2.
    firmwares = [Firmware(p) for p in (PRIOR_ELF,ELF)]
    g, f = 0x20007400, 0x20007500
    seen = set()
    cases = 0
    for field in (float("nan"),float("inf"),-34.,-2.,0.,13.,17.,20.,34.):
        for rotor in (-20.,0.,7.,11.,12.,16.,float("-inf")):
            for q in (-32,0,24,243,500):
                for frames in (0,254,255):
                    out = []
                    for fw in firmwares:
                        fw.cpu.mem_write(g,struct.pack("<4fiiHBx",843.,frames*field,frames*rotor,
                                                       frames*1.2,q*frames,300*frames,frames,1))
                        fw.cpu.mem_write(f,b'\xa5'*32)
                        for reg, value in zip((arm.UC_ARM_REG_S0,arm.UC_ARM_REG_S1,arm.UC_ARM_REG_S2),
                                              (1.2,field,rotor)):
                            fw.cpu.reg_write(reg,struct.unpack("<I",struct.pack("<f",value))[0])
                        result=fw.call("air56_field_check",g,(843<<16)|(q&65535),300,f)
                        data=bytes(fw.cpu.mem_read(f,32))
                        if result:
                            assert data[:8]==bytes(8) and int.from_bytes(data[8:10],"little")==result
                        else:
                            assert data==b'\xa5'*32
                        out.append((result,bytes(fw.cpu.mem_read(g,28)),data))
                    assert out[0]==out[1],(field,rotor,q,frames,out)
                    seen.add(result)
                    cases+=1
    assert set(range(5))<=seen
    return dict(cases=cases,results=sorted(seen))


def inject_peak(target, path, tick_cost=0):
    link=UnoExchange(ELF,PAIR[1],3)
    fw=link.fw
    s=fw.sym
    fw.put(s['pACIM_LSO'],s['ACIM_LSO_Component_M1'])
    fw.put(s['ACIM_LSO_Component_M1']+36,s['FOCVars'])
    fw.call('ACIM_LSO_Init',s['ACIM_LSO_Component_M1'],s['BusVoltageSensor_M1'])
    link.set_vbus(0)
    addr=s['air56_off_dwt']
    fw.put(addr+4,60)
    # Force only case 60, iteration 0. No other case is silently retried.
    visited=[]
    totals=[]
    def finish(cpu,*_):
        totals.append(cpu.reg_read(arm.UC_ARM_REG_R0))
    end=s['AIR56_DwtProbeEnd.constprop.0']&~1
    fw.cpu.hook_add(UC_HOOK_CODE,finish,begin=end,end=end)
    def delay(cpu,*_):
        visited.append(True)
        if len(visited)==path:
            fw.instructions+=target
            fw.put(s['air56_dwt_systick_cycles'],tick_cost)
    a=s['AIR56_RecordHistory']&~1
    fw.cpu.hook_add(UC_HOOK_CODE,delay,begin=a,end=a)
    fw.calculate_dwt=True
    for i in range(60,64):
        for j in range(8):
            fw.call('AIR56_OffDwtIteration',i,j)
    fw.calculate_dwt=False
    _,count,total,_,failures=fw.words(addr,5)
    assert count==64 and len(visited)==len(totals)==96 and total==max(totals)
    assert bool(fw.call('AIR56_OffDwtReady'))==(total<=4000)
    assert failures==int(total>4000)
    packet=link.send()[1]
    assert packet[17]==0 and packet[37]==failures and packet[38]==64
    assert int.from_bytes(packet[19:23],'little')==total
    detail=int.from_bytes(packet[27:31],'little')
    if failures:
        assert irq.trace(fw)['rows'][0]==dict(case=60,iteration=0,path=path,total=total,
                                               systick=tick_cost,safety=0,scheduler=0)
        assert detail==0x56000000 | 60 | (path<<9) | (bool(tick_cost)<<11) | (min(tick_cost,4095)<<12)
    else:
        assert detail==0
    assert not (fw.get(TIM1+0x44)&0x8000)
    return total,packet,totals[:3]


def verify_wire():
    # Exercise the compiled receiver on genuine frames from the emulated Nucleo.
    frames=[]
    # Force the same new-maximum branch in the logger as the boundary
    # injections. Otherwise VF/START do not update fast_max after FOC.
    for path in (1,2,3):
        _,_,baseline=inject_peak(2000,path)
        base=baseline[path-1]-2000
        for target in (4000,4001,4011,4014,9600):
            total,frame,_=inject_peak(target-base,path,6000 if target==9600 else 0)
            assert total==target,(target,total)
            frames.append(frame)
    source=r"""
#include <cassert>
#include <cstdio>
#include "research_wire.h"
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
int main(){
#ifdef _WIN32
    _setmode(_fileno(stdin),_O_BINARY);
#endif
    xp_receiver r={};
    uint8_t p[UV3_FRAME];
    while(fread(p,1,sizeof p,stdin)==sizeof p){
        assert(xp_receive(&r,p,2026121604U,true,1));
        assert(!r.estimate_valid && r.rpm_est==0);
        printf("%u\n",unsigned(r.off_peak));
        p[27]^=1;
        assert(!xp_receive(&r,p,2026121604U,true,2));
        p[27]^=1;
        p[17]=1;
        xp_put(p+27,0x42c80000U);
        uv3_seal(p);
        assert(xp_receive(&r,p,2026121604U,true,3));
        assert(r.estimate_valid && r.rpm_est==100.0f && !r.off_peak);
    }
}
"""
    with tempfile.TemporaryDirectory() as work:
        unit=Path(work)/'rx.cpp'
        unit.write_text(source.replace("2026121604U",f"{PAIR[1]}U"))
        exe=unit.with_suffix('.exe')
        subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror','-I',OUT/'UNOQ_MOTOR',
                        unit,'-o',exe],check=True)
        words=subprocess.check_output([exe],input=b''.join(frames)).decode().splitlines()
    assert len(words)==len(frames)
    web=load_server_module(OUT)
    for i,(frame,word) in enumerate(zip(frames,words)):
        total=int.from_bytes(frame[19:23],'little')
        kv=dict(off_peak=word,foc_timing_fault=str(frame[37]),foc_timing_cases=str(frame[38]),
                algorithm_fast_cycles=str(total))
        decoded=web._off_peak(kv)
        if total==4000:
            assert decoded is None and int(word)==0
        else:
            assert decoded==dict(case=60,iteration=0,path=('FOC','VF','START')[i//5],
                                 systick_seen=total==9600,systick_cycles_capped=4095 if total==9600 else 0)
            assert web._off_peak(dict(kv,foc_timing_fault='0')) is None
    return dict(paths=3,frames=len(words),injected_totals=[4000,4001,4011,4014,9600])


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    assert fingerprint(OUT)==json.loads((OUT/'prebuild.json').read_bytes())
    s=Firmware(ELF).sym
    for name in ('AIR56_LsoStep','ACIM_LSO_CalcAngleVoltage','ACIM_LSO_CalcAngle'):
        assert s['_sccmram']<=s[name]<s['_eccmram']
    result=dict(pair=PAIR,pc_only=True,hardware_cycles_verified=False,elf_sha256=digest(ELF),
                ccm_code_bytes=test_ccm_startup(ELF),ccm_free=0x10002800-s['__air56_cpu_bss_end'])
    assert result['ccm_free']>=0
    result['field']=compare_field()
    print('Guard records',result['field'])
    old,a=profile(PRIOR_ELF)
    new,b=profile(ELF)
    assert a==b
    assert (60*24,32) in old['memset_calls'] and not new['memset_calls']
    assert new['case60_first']<old['case60_first']
    result.update(feedback_matches=len(a),before=old,after=new)
    print('ARM instructions',old['max_by_path'],new['max_by_path'],old['case60_first'],new['case60_first'])
    result['wire']=verify_wire()
    print('Injected',result['wire'])
    with patch.object(schedule,'ELF',ELF),patch.object(irq,'ELF',ELF):
        result['scheduler']=schedule.schedule_cases()
        result['attribution']=irq.profile_failure(irq.profile_systick())
    result['observer']=test_observer_replay(PRIOR_ELF,ELF)
    print('Observer',result['observer'])
    (OUT/'cold_dwt.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    print("PASS",PAIR)


if __name__=="__main__":
    main()
