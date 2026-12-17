"""Sparse paired ADC reads from the published RAM word. SWD hot plug, OFF only."""
import json
import re
import statistics
import subprocess
from datetime import datetime

from audit_air56_idle_noise import describe, compare_read_rates
from air56_passive_logic_1506 import observe
from read_air56_start_guard import (PAIR, OUT, ROOT, SWD, board_ports, check_report, digest, images,
    inspect_layout, io, passive_frame_progress, require, transaction_module)


def sample():
    require(__debug__ and "mode=HotPlug" in SWD and "sn="+io.STLINK_SERIAL in SWD,"HotPlug")
    ui=transaction_module()
    proof=json.loads((OUT/"service_verification.json").read_bytes())
    check_report(proof, PAIR, OUT)
    elf,_,binary=images(OUT)
    success=[p.parent for p in OUT.glob("hardware_install_r*/report.json") if json.loads(p.read_bytes())["passed"]]
    require(len(success)==1 and (success[0]/"nucleo_1512_flash_readback.bin").read_bytes()==binary.read_bytes(),
            "Flash readback")
    s,_=inspect_layout(elf)
    sector=(s["PWM_Handle_M1"]+122)&~3
    stamp=s["air56_adc_stamp"]
    raw=s["air56_trip_raw_pair"]
    require(all(0x20000000 <= addr < 0x20005800 for addr in [sector,stamp,raw]),"RAM addresses")
    def status():
        board_ports()
        row=observe()
        ui.service_status(row)
        sd=row["mc_sd_live"]
        require(row["bp_vdc"]<=2 and row["mc_fault_occurred_mask"]==4 and not row["mc_bad"]
                and sd["config_ok"] and sd["level"]=="HIGH" and sd["break_irq_enabled"], "OFF")
        return row
    previous=status()
    folder=ROOT/"artifacts/air56_idle_watch_1512"/("sparse_"+datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    folder.mkdir(parents=True)
    print(folder,flush=True)
    def write(name,obj):
        with (folder/name).open("x", encoding="utf-8") as file:
            json.dump(obj,file,indent=2,ensure_ascii=False)
    write("before.json",previous)
    guards=[(0x40012c0c,8),(0x40012c44,4),(0x48000010,4),(sector,4),(stamp,4)]
    size=160
    req=[v for a,n in guards+[(raw,4)]*size+guards for v in ("-r32",hex(a),str(n))]
    batches=[]
    for i,rate in enumerate([8000,1000,1000,8000]*8):
        if i and i%8==0:
            current=status()
            passive_frame_progress(previous,current)
            previous=current
        log=subprocess.check_output(SWD+[f"freq={rate}"]+req,timeout=14,encoding="utf-8",errors="replace")
        (folder/f"samples_{i}.log").write_text(log,encoding="utf-8")
        require(io.STLINK_SERIAL in log and "Hot Plug" in log and
                re.search(rf"SWD freq\s*:\s*{rate} KHz",log),"SWD identity/rate")
        def words(addr):
            return [int(x,16) for x in re.findall(rf"(?im)^\s*0x{addr:08x}\s*:\s*([0-9a-f]{{8}})\b",log)]
        sectors=[(w>>16)&255 for w in words(sector)]
        irqs=re.findall(r"(?im)^\s*0x40012c0c\s*:\s*(\w{8})\s+(\w{8})",log)
        require(len(irqs)==len(words(0x40012c44))==len(words(0x48000010))==2
                and all(int(ie,16)&128 and not int(sr,16)&0x180 for ie,sr in irqs)
                and all(w&0xff000==0x93000 for w in words(0x40012c44))
                and all(w&64 for w in words(0x48000010)), "Output/Break state")
        stamps=words(stamp)
        require(sectors==[0,0] and len(stamps)==2 and 0<(stamps[1]-stamps[0])%2**32<2**31,"ADC progress")
        pairs=[[v&65535,v>>16] for v in words(raw)]
        require(len(pairs)==size and all(not (a|b)&15 for a,b in pairs),"ADC data")
        batches.append(dict(pairs=pairs,stamp=stamps,sector_zero_based=sectors,swd_khz=rate))
    after=status()
    passive_frame_progress(previous,after)
    write("after.json",after)
    write("batches.json",batches)
    pairs=[p for b in batches for p in b["pairs"]]
    summary=describe(pairs)
    x,y=summary["median_left_aligned"]
    large=[(a-x,b-y) for a,b in pairs if abs(a-x+b-y)>64*16]
    summary.update(pair=PAIR, measured_current=False, hardware_motor_commands=0,
                   elf_sha256=digest(elf),read_rates=compare_read_rates(batches),
                   abs_sum_gt_64=len(large),same_sign=sum(a*b>0 for a,b in large),
                   sd_lsb12=[statistics.stdev(c)/16 for c in zip(*pairs)])
    write("summary.json",summary)
    print(json.dumps(summary))


if __name__=="__main__":
    sample()

