"""Read the 1608 OFF RAM snapshot over ST-Link and the status API over Wi-Fi. No writes to the stand."""
import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request

from install_air56_adc_window import SWD, io, board_ports
from install_air56_lso_uno_capture import parse_registers


def require(ok, label):
    if not ok:
        raise RuntimeError(label)


def stamp():
    return datetime.datetime.now().isoformat(timespec="milliseconds")


def status():
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            "http://192.168.1.138:8080/api/status",timeout=2) as res:
        b=json.load(res)["data"]
    return {k:b[k] for k in ("ts","linux_boot_id","fw_build","mc_fw_build","bp_vdc","pwm","state",
            "hmi_hv_armed","hmi_hv_started","run_id","bp_temp_c","bp_temp_age_ms","mc_fault_current_mask",
            "mc_fault_occurred_mask","mc_age_ms","mc_sd_live","bp_seq","bp_vbus_age_ms","mc_transport_fault")}


def cli(args):
    raw=subprocess.check_output(SWD+args,timeout=10,text=True,errors="replace",stderr=subprocess.STDOUT)
    require(io.STLINK_SERIAL in raw and "Hot Plug" in raw and "0x468" in raw,"ST-Link identity")
    return raw


def capture(d):
    require("sn=003A002C3335510933383531" in SWD and "mode=HotPlug" in SWD,"probe")
    board_ports()
    d.mkdir()
    t0=time.monotonic()
    epoch=None
    n=0
    with (d/"readings.jsonl").open("x",encoding="utf-8",buffering=1) as out:
        while time.monotonic()-t0<240 and not (d/"finish").exists():
            start=time.monotonic()
            row=dict(n=n,local=stamp())
            try:
                b=status()
                row["hmi"]=b
                require((b["fw_build"],b["mc_fw_build"])==(2026121607,2026121608),"pair")
                require(b["state"]=="SAFE" and b["pwm"]==b["run_id"]==b["hmi_hv_armed"]==b["hmi_hv_started"]==0,"not OFF")
                require(0<=b["bp_vdc"]<20 and max(b["mc_age_ms"],b["bp_vbus_age_ms"],b["bp_temp_age_ms"])<300 and not b["mc_transport_fault"],"bus or freshness")
                if n==0:
                    require(b["mc_sd_live"]["config_ok"] and b["mc_sd_live"]["break_irq_enabled"]
                            and b["mc_sd_live"]["level"]=="HIGH","SD")
                    epoch=b["linux_boot_id"]
                    raw=cli(["-u","0x08000000","131072",str(d/"image.bin")])
                    (d/"verify.log").write_text(raw)
                    require(hashlib.sha256((d/"image.bin").read_bytes()).hexdigest()=="e8bafd253174511eb3f5ccbd206dc6a26fb816f22fa610b97fef5ffa046f76f2","image")
                require(b["linux_boot_id"]==epoch,"Uno restarted")
                args=["-r32","0x40012c44","4","-r32","0x2000508c","4","-r32","0x20001950","68",
                      "-r32","0x20000154","4","-r32","0x50000030","4"]+["-r32","0x200019dc","4"]*64
                raw=cli(args)
                reg=parse_registers(raw)
                require(not reg[0x40012c44]&0x8000,"MOE")
                v=[int(x,16) for x in re.findall(r'0x200019DC\s*:\s*([0-9A-F]{8})',raw)]
                require(len(v)==64 and all(not x&0x000f000f for x in v),"pair data")
                row.update(pc2=reg[0x20000154]>>16,tick=reg[0x2000508c],bdtr=reg[0x40012c44],
                           history=[reg[0x20001950+4*k] for k in range(17)],rank=(reg[0x50000030]>>6)&31,
                           vw=[[(x&65535)//16,x>>20] for x in v],end=stamp())
                require(reg[0x20001954]==16000,"idle interval interrupted")
            except Exception as exc:
                row["error"]=str(exc)
                print(json.dumps(row),file=out)
                raise
            print(json.dumps(row),file=out)
            if n%25==0:print(n,row["local"],row["pc2"],b["bp_vdc"],flush=True)
            n+=1
            time.sleep(max(0,0.65-(time.monotonic()-start)))
    print("Finished",n,flush=True)


if __name__=="__main__":
    capture(Path(sys.argv[1]))
