"""Read the installed 1511/1512 HMI via Wi-Fi and STM32 input levels via HotPlug."""
import json
import re
import subprocess
import urllib.request
from datetime import datetime

from read_air56_start_guard import (PAIR, OUT, ROOT, SWD, board_ports, check_report, digest, images,
    inspect_layout, io, passive_frame_progress, require, transaction_module)


class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def main(*, pair=PAIR, service=OUT, transaction=transaction_module):
    require(__debug__ and "mode=HotPlug" in SWD and "sn="+io.STLINK_SERIAL in SWD,"HotPlug")
    board_ports()
    ui=transaction()
    proof=json.loads((service/"service_verification.json").read_bytes())
    check_report(proof, pair, service)
    folder=ROOT/f"artifacts/air56_idle_watch_{pair[1]%10000:04d}"/("pins_"+datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    folder.mkdir(parents=True)
    print(folder,flush=True)
    url="http://192.168.1.138:8080/"
    http=urllib.request.build_opener(urllib.request.ProxyHandler({}),Direct)
    def get(uri):
        with http.open(url+uri,timeout=5) as response:
            return response.read()
    def state():
        data=json.loads(get("api/status"))
        require(data.get("ok") is True,"No telemetry")
        row=data["data"]
        ui.service_status(row)
        sd=row["mc_sd_live"]
        require(row["bp_vdc"]<=2 and row["mc_fault_occurred_mask"]==4 and not row["mc_bad"]
                and sd["config_ok"] and sd["level"]=="HIGH" and sd["break_irq_enabled"], "OFF")
        return row
    prior=state()
    for file,uri in (("app.js","app.js"),("style.css","style.css"),("index.html","")):
        require(get(uri)==(service/"web_hmi/static"/file).read_bytes(),"Panel: "+file)
    checks=[]
    base=0x40012c00
    a,b=0x48000010,0x48000410
    guards=[(base+12,8),(base+68,4),(base+96,4)]
    size=80
    req=[v for addr,n in guards+[(a,4),(b,4)]*size+guards for v in ("-r32",hex(addr),str(n))]
    for i in range(10):
        board_ports()
        log=subprocess.check_output(SWD+req,timeout=12,encoding="utf-8",errors="replace")
        (folder/f"pins_{i}.log").write_text(log,encoding="utf-8")
        require(io.STLINK_SERIAL in log and "Hot Plug" in log,"SWD identity")
        def words(addr):
            return [int(x,16) for x in re.findall(rf"(?im)^\s*0x{addr:08x}\s*:\s*([0-9a-f]{{8}})\b",log)]
        irqs=re.findall(r"(?im)^\s*0x40012c0c\s*:\s*(\w{8})\s+(\w{8})",log)
        require(len(irqs)==len(words(base+68))==2 and all(int(ie,16)&128 and not int(sr,16)&0x180 for ie,sr in irqs)
                and all(w&0xff000==0x93000 for w in words(base+68)) and words(base+96)==[0x201]*2,"Timer state")
        pa,pb=words(a),words(b)
        require(len(pa)==len(pb)==size and all(w&0x7c0==0x40 for w in pa)
                and all(w&3==0 for w in pb),"Unexpected SD or PWM level")
        row=state()
        delta=passive_frame_progress(prior,row)
        checks.append(dict(new_frames=delta,age_ms=row["mc_age_ms"],bus=row["bp_vdc"],seq=row["mc_seq"],
                           errors=row["mc_bad"],cold_resyncs=row["mc_uart_startup"]["cold_resyncs"]))
        prior=row
    result=dict(pair=pair,OFF=True, wifi_url=url, matched_assets=3,checks=checks,
                samples_per_pin=size*len(checks),pwm_high_seen=False,sd_low_seen=False,
                dynamic_break_test=False, motor_commands=0)
    (folder/"result.json").write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
    return folder


if __name__=="__main__":
    main()

