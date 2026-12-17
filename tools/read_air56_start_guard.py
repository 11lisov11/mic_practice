"""Passive OFF diagnostics on the verified 1511/1512 USB pair. No motor commands."""
from datetime import datetime
import json
import subprocess
import time

from air56_release_guard import check_report, require, diagnostic_blocker, passive_frame_progress
from air56_start_guard_service import transaction_module
from audit_air56_idle_watch import decode_watch, powered, phases, crosses, AMP, decode_trip
from install_air56_lso_timing_aspep import SWD, inspect_layout, images, parse_registers
from install_air56_start_guard import OUT, PAIR, ROOT, board_ports, io, digest


def replay(record):
    """The recorder retains the largest step. Either side can be the outlier."""
    import verify_air56_break_adc_timeline as tl
    tl.ELF,tl.PAIR=images(OUT)[0],PAIR
    trip,probe=tl.original_capture()
    results=[]
    for r in powered():
        if "offsets" not in r:
            continue
        v,w=r["offsets"]
        frames=[]
        for pair in record["raw_pairs"]:
            currents=phases(pair,(v,w))
            frame=dict(max_phase_equivalent_A=max(map(abs,currents))*AMP,
                       predicted_trip=crosses(currents))
            if frame["predicted_trip"]:
                stimulus=dict(trip,jdr1=tuple(pair),offset_counts=(trip["offset_counts"][0],v,w))
                simulated=dict(probe,zero_v=[v,probe["zero_v"][1]])
                link,_,event=tl.replay(stimulus,simulated,"adc_only")
                frozen=decode_trip(bytes(link.fw.cpu.mem_read(link.s["air56_trip_record"],64)),event["start_ms"])
                require(frozen["phase_counts"]==currents and frozen["jdr1"]==tuple(pair)
                        and event["break_first_irq_tick"] is None and not link.fw.get(tl.TIM1_BDTR)&tl.MOE,
                        "ADC replay mismatch")
                frame["emulated_cutoff"]=True
            frames.append(frame)
        results.append(dict(zero_source=r["native"],offsets=[v,w],frames=frames))
    require(len(results)==4,"Offset archive")
    return results


def read():
    require(__debug__ and "mode=HotPlug" in SWD and "sn="+io.STLINK_SERIAL in SWD,"Probe identity")
    ui=transaction_module()
    proof=json.loads((OUT/"service_verification.json").read_bytes())
    check_report(proof,PAIR,OUT)
    success=[p for p in OUT.glob("hardware_install_r*/report.json") if json.loads(p.read_bytes())["passed"]]
    require(len(success)==1,"Successful installation required")
    report=json.loads(success[0].read_bytes())
    elf,_,binary=images(OUT)
    require(report["pair"]==list(PAIR) and report["nucleo_hex_readback_sha256"]==digest(binary)
            and report["uno_flash_readback_sha256"]==proof["images_sha256"]["UNOQ-LSO_CAPTURE.elf-zsk.bin"]
            and report["DWT"]["passed"], "Readback")
    symbols,_=inspect_layout(elf)
    def status():
        from air56_passive_logic_1506 import observe
        board_ports()
        row=observe()
        ui.service_status(row)
        sd=row["mc_sd_live"]
        require(not diagnostic_blocker(row) and row["bp_vdc"]<=2 and row["mc_fault_occurred_mask"]==4
                and sd["config_ok"] and sd["break_irq_enabled"] and sd["level"]=="HIGH","Not idle")
        return row
    a=status()
    folder=ROOT/"artifacts/air56_idle_watch_1512"/datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    folder.mkdir(parents=True)
    print(folder,flush=True)
    def save(name,data):
        with (folder/name).open("x",encoding="utf-8") as file:
            json.dump(data,file,ensure_ascii=False,indent=2)
    save("before.json",a)
    base=symbols["air56_idle_watch"]
    blocks=[(base,68),(symbols["uwTick"],4),(0x40012c0c,8),(0x40012c44,4),
            (0x40012c60,4),(0x48000010,4),(0x50000308,4),(0x5000000c,16),(0x5000010c,16)]
    args=[v for addr,n in blocks for v in ("-r32",hex(addr),str(n))]
    rows=[]
    for i in range(8):
        log=subprocess.check_output(SWD+args,timeout=12,encoding="utf-8",errors="replace")
        (folder/f"sample{i}.log").write_text(log,encoding="utf-8")
        require(io.STLINK_SERIAL in log and "Hot Plug" in log,"Probe identity")
        reg=parse_registers(log)
        require(reg[0x40012c44]&0xff000==0x93000 and reg[0x40012c0c]&128
                and not reg[0x40012c10]&0x180 and reg[0x48000010]&64 and reg[0x40012c60]==0x201,
                "PWM or Break changed")
        words=[reg[base+4*j] for j in range(17)]
        if not words[0]&1 and words[1]==16000 and words[10] and not words[16]:
            item=decode_watch(words)
            rows.append(dict(item,tick=reg[symbols["uwTick"]],read_index=i))
            if len(rows)>=3 and all(r["peak_index"]==item["peak_index"] and r["raw_pairs"]==item["raw_pairs"]
                                   for r in rows[-3:]):
                break
        time.sleep(.25)
    b=status()
    save("after.json",b)
    delta=passive_frame_progress(a,b)
    require(len(rows)>=3 and all(r["peak_index"]==rows[-1]["peak_index"] and r["raw_pairs"]==rows[-1]["raw_pairs"]
                                for r in rows[-3:]),"No stable capture")
    require(all(x["compared"]<y["compared"] and x["tick"]<y["tick"] for x,y in zip(rows,rows[1:])),
            "ADC stalled")
    evidence=dict(pair=PAIR,moe=False,reads=rows,uart_progress=delta,physical_current_measured=False,
                  motor_commands=0,elf_sha256=digest(elf),offline_replay=replay(rows[-1]))
    save("audit.json",evidence)
    print(json.dumps(rows[-1]))
    print("UART progress",delta,"nominal equivalents",evidence["offline_replay"][0])


if __name__=="__main__":
    read()

