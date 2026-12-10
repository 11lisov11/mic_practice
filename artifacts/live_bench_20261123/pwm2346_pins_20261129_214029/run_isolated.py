from pathlib import Path
import subprocess,struct,time,json,urllib.request,datetime
from saleae import automation as a
p=Path(__file__).resolve().parent
out=p/('scope_'+datetime.datetime.now().strftime('%H%M%S_%f'));out.mkdir()
exe=next(Path('C:/ST').rglob('openocd.exe')); scripts=next(Path('C:/ST').rglob('stm32g4x.cfg')).parents[1]
sy=json.loads((p/'symbols.json').read_text())
def oc(name,cmd):
 r=subprocess.run([exe,'-s',scripts,'-f','interface/stlink-dap.cfg','-c','transport select dapdirect_swd','-c','adapter serial 003A002C3335510933383531','-c','gdb_port disabled; tcl_port disabled; telnet_port disabled','-f','target/stm32g4x.cfg','-c','init; if {([mrw 0xe0042000] & 0xfff) != 0x468} {error target}; '+cmd+'; shutdown'],cwd=out,capture_output=True,timeout=15)
 (out/(name+'.log')).write_bytes(r.stdout+r.stderr);r.check_returncode()
def rep(name):
 oc(name,f'dump_image {name}.bin {sy["mic_pin_report"]:#x} 256')
 w=struct.unpack('<64I',(out/(name+'.bin')).read_bytes());print(name,w[0:13],hex(w[17]),w[19:25],flush=True)
 assert w[0]==0x314e4950 and w[4]==w[61] and not w[4]%2
 return w
def status():
 d=json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open('http://192.168.1.138:8080/api/status',timeout=3))['data']
 return {k:d.get(k) for k in ['mc_fw_build','pwm','state','bp_vbus_age_ms','bp_vdc']}
s=status();print(out,s,flush=True);assert s['state']=='SAFE' and s['pwm']==0 and s['mc_fw_build']==2026112346 and s['bp_vbus_age_ms']<300 and s['bp_vdc']<20
img=(p/'isolated_pwm.bin').read_bytes()
with a.Manager.connect(port=10430,connect_timeout_seconds=3) as m:
 dev=next(d for d in m.get_devices() if d.device_id=='A7D1BB81883C0092' and not d.is_simulation)
 oc('prior','if {[mrw 0x40012c44] & 0x8000} {error active}; dump_image prior_sram.bin 0x20000000 32768')
 try:
  oc('sram',f'reset halt; load_image ../isolated_pwm.bin 0x20000000 bin; dump_image readback.bin 0x20000000 {len(img)}; mww 0xe000ed08 0x20000000; reg msp {sy["sp"]:#x}; resume {sy["pc"]&~1:#x}; sleep 450')
  assert (out/'readback.bin').read_bytes()==img
  w=rep('before');assert w[5:8]==(0,0,0) and w[11]==170000000 and w[19:23]==(5312,2656,2420,2892) and w[23]&64 and not w[24] and w[53]==0x555 and w[17]&0xd000==0x1000 and w[17]&255==114
  with m.start_capture(device_id=dev.device_id,device_configuration=a.LogicDeviceConfiguration(enabled_digital_channels=list(range(7)),digital_sample_rate=12000000),capture_configuration=a.CaptureConfiguration(capture_mode=a.TimedCaptureMode(duration_seconds=4))) as c:
   time.sleep(.18)
   try:oc('one_request',f'mww {sy["mic_pin_request"]:#x} 0x50494e35')
   finally:
    c.wait(); c.save_capture(str(out/'active.sal')); c.export_raw_data_csv(directory=str(out),digital_channels=list(range(7)))
  w=rep('after');assert w[5:8]==(2,0,1) and w[12]==4096 and not w[17]&0x8000
 finally:
  oc('restore','reset run; sleep 600; dump_image bdtr_after.bin 0x40012c44 4')
  b=struct.unpack('<I',(out/'bdtr_after.bin').read_bytes())[0];print('after reset',hex(b));assert b&0x9000==0x1000
