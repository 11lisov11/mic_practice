"""Read the existing 1506 OFF monitor via HotPlug. No halt, reset, drive or writes."""
from datetime import datetime
import json
import subprocess
import time

from air56_passive_logic_1506 import board_ports, observe, save, io
from air56_release_guard import require, diagnostic_blocker
from air56_service_web import service_status
from audit_air56_idle_watch import ROOT, RELEASE, ELF, sha, audit
from install_air56_lso_timing_aspep import SWD, inspect_layout, parse_registers


def status():
    board_ports()
    row=observe()
    service_status(row)
    require(not diagnostic_blocker(row) and row["bp_vdc"]<=2 and row["mc_sd_live"]["config_ok"]
            and row["mc_sd_live"]["level"]=="HIGH" and row["mc_sd_live"]["break_irq_enabled"],
            "Expected USB service mode")
    return row


def read():
    require(__debug__ and "mode=HotPlug" in SWD and "sn="+io.STLINK_SERIAL in SWD,"Probe identity")
    report=json.loads((RELEASE/"service_verification.json").read_bytes())
    require(sha(ELF)==report["images_sha256"][ELF.name],"Release ELF")
    symbols,_=inspect_layout(ELF)
    folder=ROOT/"air56_idle_watch_1506"/datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    before=status()
    folder.mkdir(parents=True)
    save(folder/"before.json",before)
    print(folder,flush=True)
    # Configuration and SRAM only. Never read ADC_DR or JDR as part of this test.
    blocks=[(symbols["air56_idle_watch"],68),(symbols["uwTick"],4),(0x40012c0c,8),
            (0x40012c44,4),(0x48000010,4),(0x50000308,4),(0x40012c60,4),
            (0x5000000c,16),(0x5000010c,16),(0x40021088,4)]
    args=[value for address,size in blocks for value in ("-r32",hex(address),str(size))]
    for i in range(3):
        data=subprocess.check_output(SWD+args,encoding="utf-8",errors="replace",timeout=10)
        with (folder/f"sample{i}.log").open("x",encoding="utf-8") as file:
            file.write(data)
        require(io.STLINK_SERIAL in data and "Hot Plug" in data,"Connected probe")
        reg=parse_registers(data)
        require(reg[0x40012c44]&0xd000==0x1000 and reg[0x40012c0c]&128
                and not reg[0x40012c10]&128 and reg[0x48000010]&64,"Output or Break state")
        time.sleep(.15)
    save(folder/"after.json",status())
    result=audit(folder)
    save(folder/"audit.json",result)
    # A non-atomic SWD read may straddle a sample. Retain all raw observations,
    # but report age only from a read with matching counter and DWT evidence.
    rows = result["reads"]
    print(json.dumps(next((row for row in rows if row["nominal_age_s"] is not None), rows[0])))


if __name__=="__main__":
    read()
