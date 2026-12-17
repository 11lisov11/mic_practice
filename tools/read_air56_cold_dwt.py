"""Passive OFF diagnostics on the installed 1603/1604. No programming or reset."""
from datetime import datetime
import json
import struct
import subprocess
import time

from air56_passive_logic_1506 import observe
from air56_release_guard import require, passive_frame_progress, diagnostic_blocker, check_report
from install_air56_cold_dwt import (OUT, PAIR, ROOT, SWD, board_ports, transaction_module,
                                   io, inspect_layout, images, digest)
from install_air56_lso_uno_capture import parse_registers
from read_air56_off_dwt_irq import TRACE, decode_irq_trace

ARCHIVE = ROOT/"artifacts/air56_idle_watch_1604"


def safe_status():
    state=observe()
    sd=state.get("mc_sd_live") or {}
    require((state["fw_build"],state["mc_fw_build"])==PAIR and state["bp_fw_build"]==PAIR[1]
            and state["state"]=="SAFE" and not state["hmi_hv_armed"] and not state["hmi_hv_started"]
            and not state["pwm"] and not state["run_id"] and state["bp_vbus_valid"]==1
            and 0<=state["bp_vdc"]<20 and 0<=state["bp_vbus_age_ms"]<300
            and 0<=state["mc_age_ms"]<300 and sd.get("level")=="HIGH"
            and sd.get("config_ok") and sd.get("break_irq_enabled")
            and not diagnostic_blocker(state), "OFF status")
    return state


def read():
    require(__debug__ and "mode=HotPlug" in SWD and "sn="+io.STLINK_SERIAL in SWD,"HotPlug")
    board_ports()
    check_report(json.loads((OUT/"service_verification.json").read_bytes()),PAIR,OUT)
    fw=images(OUT)[0]
    sym,_=inspect_layout(fw)
    folder=ARCHIVE/("usb_"+datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    folder.mkdir(parents=True)
    print(folder,flush=True)
    def save(name,data):
        with (folder/name).open("x",encoding="utf-8") as f:
            json.dump(data,f,ensure_ascii=False,indent=2)
    a=safe_status()
    save("before.json",a)
    addresses=[(sym["uwTick"],4),(0x40021094,4),(0x40012c0c,8),(0x40012c44,4),
               (0x40012c60,4),(0x48000010,4),(sym["air56_off_peak_detail"],4)]
    args=[v for addr,n in addresses for v in ("-r32",hex(addr),str(n))]
    for key,n in (("air56_off_dwt",532),("air56_off_irq_trace",TRACE.size)):
        args+=["-u",hex(sym[key]),str(n),str(folder/(key+".bin"))]
    board_ports()
    log=subprocess.check_output(SWD+args,timeout=25,encoding="utf-8",errors="replace")
    (folder/"read.log").write_text(log,encoding="utf-8")
    require(io.STLINK_SERIAL in log and "Hot Plug" in log,"Probe identity")
    reg=parse_registers(log)
    require(reg[0x40012c44]&0xff000==0x93000 and reg[0x40012c0c]&128
            and not reg[0x40012c10]&0x180 and reg[0x48000010]&64 and reg[0x40012c60]==0x201,
            "PWM or Break changed")
    raw=(folder/"air56_off_dwt.bin").read_bytes()
    magic,count,peak,obs,failures,*rows=struct.unpack("<133I",raw)
    detail=reg[sym["air56_off_peak_detail"]]
    irq=decode_irq_trace((folder/"air56_off_irq_trace.bin").read_bytes())
    require(magic==0x414c5331 and count==64 and peak==max(rows[:64]) and obs==max(rows[64:])
            and min(rows)>0 and detail>>24==0x56 and rows[detail&63]==peak and (detail>>9)&3,
            "Inconsistent local DWT")
    time.sleep(.25)
    b=safe_status()
    save("after.json",b)
    delta=passive_frame_progress(a,b)
    require(a["linux_boot_id"]==b["linux_boot_id"] and bool(a["linux_boot_id"]) and all(
        s["foc_timing_cases"]==count and s["algorithm_fast_cycles"]==peak and
        s["algorithm_observer_cycles"]==obs and s["foc_timing_fault"]==int(bool(failures))
        for s in (a,b)), "DWT and UART disagree")
    report=dict(pair=PAIR,linux_boot_id=b["linux_boot_id"],tick_ms=reg[sym["uwTick"]],
                rcc_csr=hex(reg[0x40021094]),bor_flag=bool(reg[0x40021094]&(1<<27)),
                cases=count,max_cycles=peak,observer_max=obs,failures=failures,irq=irq,
                peak_case=detail&63,iteration=(detail>>6)&7,path=("unknown","FOC","VF","START")[(detail>>9)&3],
                systick_seen=bool(detail&2048),systick_cycles_capped=(detail>>12)&4095,
                uart_frames=delta,bus_V=b["bp_vdc"],pwm=0,sd="HIGH",break_enabled=True,
                off_peak=b.get("off_peak"),motor_commands=0,elf_sha256=digest(fw),
                off_passed=not failures and peak<=4000 and not irq["rows"] and not irq["omitted"])
    save("report.json",report)
    print(json.dumps(report),flush=True)
    require(report["off_passed"] and "off_peak" in b and b["off_peak"] is None,"OFF qualification")
    ui=transaction_module()
    for row in (a,b):
        ui.service_status(row)
        require(not row["mc_bad"] and row["mc_uart_startup"]["qualified"]
                and not row["mc_uart_startup"]["fault_latched"], "UART startup")
    save("verified.json",report)
    return report


if __name__=="__main__":
    read()
