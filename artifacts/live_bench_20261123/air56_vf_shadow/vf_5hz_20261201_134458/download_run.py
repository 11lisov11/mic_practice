"""Read frozen 3002 pages over the Uno HMI. All commands only select capture pages."""
import csv
import json
import math
import pathlib
import struct
import sys
import time
import urllib.request

root = pathlib.Path.cwd()
sys.path.insert(0, str(root / "tools"))
from read_air56_lso_capture import AMP, HEADER, MAGIC, ROW, decode_start, decode_trip, page_data, save_capture

out = pathlib.Path(__file__).parent / "capture"
out.mkdir(exist_ok=True)
token = (root / ".unoq_ssh/control_token").read_text().strip()
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def call(path, data=None):
    request = urllib.request.Request("http://192.168.1.138:8080"+path, data=data,
        headers={"Content-Type":"application/json","X-UNOQ-Control-Token":token})
    with opener.open(request,timeout=6) as handle:
        value=json.load(handle)
    if not value.get("ok"):
        raise RuntimeError(value.get("error"))
    return value.get("data")
def status():
    s=call("/api/status")
    assert (s["fw_build"],s["mc_fw_build"])==(2026113001,2026113002)
    assert s["pwm"]==0 and s["state"]=="SAFE" and not s["bp_status"]&0x62 and s["mc_age_ms"]<300
    return s
def page(index, epoch=None):
    dest=out/f"page_{index:03}.bin"
    if dest.exists() and index:
        return page_data(dest.read_bytes(),index,epoch)
    for attempt in range(3):
        try:
            status()
            call("/api/cmd",json.dumps({"cmd":f"LSO PAGE {index}"}).encode())
            for poll in range(5):
                s=status()
                try:
                    packet=bytes.fromhex(s["mc_lso_page_hex"])
                    decoded=page_data(packet,index,epoch)
                except ValueError:
                    time.sleep(.05)
                    continue
                if dest.exists(): assert dest.read_bytes()==packet
                else: dest.write_bytes(packet)
                return decoded
        except (TimeoutError,OSError,RuntimeError) as e:
            print(index,str(e)[:120],flush=True)
    raise ValueError(f"Unavailable page {index}")
def save(name,data):
    (out/name).write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding="utf8")
run,header=page(0)
magic,start,end,count,reason,worst,fault,nsamples=HEADER.unpack(header)
assert magic==MAGIC and count<=512 and run==start&0xffff
print("header",start,end,count,reason,worst,fault,nsamples,flush=True)
save("header.json",dict(start_ms=start,end_ms=end,count=count,reason=reason,max_cycles=worst,first_fault=fault,samples=nsamples))
if reason==4:
    try:
        extra=page(259,run)[1]+page(260,run)[1]
        save("start_diagnostic.json",decode_start(extra,start,end,reason))
    except ValueError as e:print(str(e),flush=True)
    if fault==0x40:
        try:save("trip.json",decode_trip(page(257,run)[1]+page(258,run)[1],start))
        except ValueError as e:print(str(e),flush=True)
obs=[]
for i in range(274,290):
    try:record=page(i,run)[1]
    except ValueError:break
    epoch,carrier,ia,ib,va,vb,angle,bus,flux,field,rotor=struct.unpack("<II5hH3f",record)
    assert epoch==start
    obs.append(dict(carrier=carrier,time_s=carrier/16000,ia_A=ia*AMP,ib_A=ib*AMP,ic_A=(-ia-ib)*AMP,voltage_alpha_code=va,voltage_beta_code=vb,angle_code=angle,bus_V=bus,flux_A=flux,field_rad_s=field,rotor_electrical_rad_s=rotor,rotor_electrical_Hz=rotor/(2*math.pi)))
if obs:
    with (out/"shadow_lso.csv").open("w",newline="") as h:
        w=csv.DictWriter(h,fieldnames=list(obs[0]));w.writeheader();w.writerows(obs)
print("shadow",len(obs),[(r["time_s"],r["rotor_electrical_Hz"]) for r in obs[::7]],flush=True)
pages=[]
for i in range(1,(count+1)//2+1):
    pages.append(page(i,run)[1])
    if i%64==0:print("current pages",i,flush=True)
raw=header+b"".join(pages)[:count*ROW.size]
report=save_capture(raw,out)
print(report,flush=True)
