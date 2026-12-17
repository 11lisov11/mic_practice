"""Exercise actual ARM binaries against the frozen Dec 16 event. No external I/O."""
import json, struct
from unittest.mock import patch
from unicorn import UC_HOOK_MEM_WRITE
from prepare_air56_adc_window import OUT, PRIOR, ELF, PAIR, OLD, files, digest
from verify_air56_lso_timing_aspep import Firmware, TIM1, test_ccm_startup
import verify_air56_lso_start_record as fixture
import verify_air56_regular_adc_slot as slots
import verify_air56_tim1_diag as diag
from verify_air56_cold_dwt import profile
from air56_tim1_capture import decode_pin_evidence
from air56_capture_archive import decode_trip_history
from read_air56_lso_capture import page_data
from air56_break_adc_timeline import ADC_WINDOW_PAIR

EVENT = OUT.parent/"air56_idle_watch_1606/estop_review_1535/capture"
ADC = 0x50000000
GPIO = 0x48000000


def replay_inputs(elf, pair):
    pack = {p.name:p.read_bytes() for p in EVENT.glob("page_*.bin")}
    def data(i):
        return page_data(pack[f"page_{i:03}.bin"],i,1106396 & 65535)[1]
    trip, rows = decode_trip_history(pack,{n:data(n) for n in range(293,309)},1106396,pair=OLD)
    with patch.object(fixture,"NEW",pair):
        link,_,_ = fixture.startup_fixture(elf,algorithm=1,caps=3)
    fw,s=link.fw,link.s
    fw.cpu.mem_map(ADC,4096)
    pwm=s["PWM_Handle_M1"]
    fw.put(s["pwmcHandle"],pwm)
    for offset,v in zip((0x88,0x8c,0x90),trip["offset_counts"]):
        fw.put(pwm+offset,v)
    fw.put(pwm+0xa4,trip["offset_counts"][1])
    fw.put(TIM1+0x2c,5312)
    fw.put(TIM1+0x20,0x555)
    fw.put(link.mc+25,16,'B')
    fw.put(s['hBootCapDelayCounterM1'],0,'H')
    fw.call('TSK_MediumFrequencyTaskM1')
    assert fw.get(link.mc+25,'B')==4
    def deliver(row):
        fw.put(pwm+122,row['sector']-1,'B')
        fw.put(TIM1,0x131)
        fw.put(TIM1+0x24,row['cnt'])
        fw.put(TIM1+16,94)
        for k,name in enumerate(('ccr_u','ccr_v','ccr_w','ccr_sample')):
            fw.put(TIM1+0x34+4*k,row[name])
        for a,val in ((ADC,row['adc1']),(ADC+256,row['adc2'])):
            fw.put(a+0x80,val)
            fw.put(a,0x40)
            fw.put(a+0x4c,0)
        fw.put(GPIO+16,0xc0)
        fw.put(GPIO+0x410,3)
        fw.call("ADC1_2_IRQHandler")
    return link, rows, deliver


def replay(elf, pair):
    link,rows,deliver=replay_inputs(elf,pair)
    fw,s=link.fw,link.s
    for j,r in enumerate(rows):
        if j and pair==PAIR:
            fw.put(TIM1+0x24,100)
            fw.put(GPIO+16,0x740)
            fw.put(GPIO+0x410,0)
            fw.call("AIR56_PinRead",0)
        deliver(r)
        assert bool(fw.get(TIM1+0x44)&0x8000)==(j<15), j
    assert fw.get(link.trace+28)==64 and fw.get(link.trace+36)==16
    assert fw.get(s['air56_trip_record']+20)==(32128 | (31648<<16))
    post=[]
    fw.cpu.hook_add(UC_HOOK_MEM_WRITE,lambda cpu,access,addr,*args:post.append(addr),begin=TIM1+0x34,end=TIM1+0x43)
    for _ in range(7):
        # Do not log the fixture's own register injection as firmware writes.
        deliver(rows[-2])
        assert not fw.get(TIM1+0x44)&0x8000
    count=fw.get(link.trace+36)
    assert count==(16 if pair==PAIR else 23)
    assert bool(post)==(pair==OLD)
    r=dict(first_fault=64,trip_at=16,recorded_samples=count,post_trip_ccr_writes=len(post))
    if pair==PAIR:
        frame=link.send(8,0,struct.pack('<BBIBB',7,0,261,1,0xa6))
        epoch=fw.get(link.trace+12)
        raw=page_data(frame[2],261,epoch & 65535)[1]
        r['simulated_pad_levels']=e=decode_pin_evidence(raw,epoch)
        for phase in ('bottom','apex'):
            check=e[phase]
            assert check['samples']==15 and check['levels']['SD']=='high' and check['levels']['BIF']=='low'
            assert [check['levels'][n] for n in 'UH VH WH UL VL WL'.split()]==(
                ['high']*3+['low']*3 if phase=='bottom' else ['low']*3+['high']*3)
        for bad in (raw[:-1],bytes(32),raw[:4]+bytes(4)+raw[8:]):
            try:decode_pin_evidence(bad,epoch)
            except ValueError:continue
            raise AssertionError('Accepted malformed GPIO evidence')
    return r


def slot(elf, offset, blocked=False):
    writes=[]
    def setup(f):
        if writes:return
        def observe(cpu,access,addr,*args):
            writes.append([hex(addr),f.get(TIM1+0x24),bool(f.get(TIM1)&16),
                           f.get(ADC+0x4c),f.get(ADC+0x14c)])
        writes.append('watch')
        f.cpu.hook_add(UC_HOOK_MEM_WRITE,observe,begin=ADC+0x30,end=ADC+0x33)
    code,starts,_=slots.regular_case(elf,offset,queue_stuck=blocked,injected_ticks=148,perturb=setup)
    assert (code==65535 and not starts) if blocked else (code==51040 and len(starts)==1)
    return writes[1:]


def verify():
    assert PAIR==ADC_WINDOW_PAIR and files(OUT)==json.loads((OUT/"prebuild.json").read_bytes())
    proof=dict(pair=PAIR,pc_only=True,installed=False,images={p.name:digest(p) for p in (OUT/'image').iterdir()})
    for elf,pair in [(PRIOR,OLD),(ELF,PAIR)]:
        proof[str(pair[1])]=replay(elf,pair)
    old=slot(PRIOR,5160)
    assert old[0][3:]==[1,1]
    assert slot(ELF,5160,True)==[]
    cases=[]
    for pos in [0,1,4000,4999,5160,5184,5210,5290,5311,5312,5512,5568,6300,9300,9840,9856,10500,10623]:
        w=slot(ELF,pos)
        assert len(w)==1 and w[0][2:]==[True,0,0] and 720<w[0][1]<=5056,w
        cases.append(w[0][1])
    proof.update(sqr1_before=old,sqr1_after=cases,blocked_write=False)
    proof["ccm_size"]=test_ccm_startup(ELF)
    f=Firmware(ELF)
    proof['ccm_remaining']=0x10002800-f.sym['__air56_cpu_bss_end']
    proof['sram_after_reserve']=f.sym['_estack']-f.sym['_end']-0x600
    assert min(proof['ccm_remaining'],proof['sram_after_reserve'])>=0
    with patch.multiple(diag,ELF=ELF,PAIR=PAIR):
        proof['probe']=diag.check_record()
        proof['modes']=diag.check_modes()
    _,before=profile(PRIOR)
    metrics,after=profile(ELF)
    assert before==after
    proof['same_off_vectors']=len(after)
    proof['off_max_instructions']=metrics['max_by_path']
    (OUT/'verification.json').write_text(json.dumps(proof,indent=2))
    print(proof)


if __name__=="__main__":
    if not __debug__: raise RuntimeError("Enable assertions")
    verify()
