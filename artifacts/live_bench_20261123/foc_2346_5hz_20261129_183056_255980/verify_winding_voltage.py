"""Reconstruct commands offline. No connection to either board."""
from pathlib import Path
import hashlib
import json
import math
import struct
import sys

import numpy as np

run = Path(__file__).resolve().parent
cap = run / "capture"
stage = run.parent / "air56_start_quadrature"
root = next(p for p in run.parents if (p/"tools/read_air56_lso_capture.py").is_file())
sys.path[:0] = [str(root/"tools"),str(root)]
import verify_air56_bootstrap as boot
from read_air56_lso_capture import AMP, HEADER, page_data, decode_start_balance, decode_start_q, decode_stationary_drive, decode_axis_sample, decode_start_common_mode, decode_start
from motor_identification.model import MotorParameters, MotorState, _step

def load(path):
    return json.loads(path.read_text(encoding="utf8"))
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
elf = next((stage/"image").glob("*.elf"))
assert sha(elf)==load(stage/"usb_install_manifest.json")["images_sha256"][elf.name]
assert sha(cap/"capture.bin")==load(cap/"report.json")["sha256"]
epoch,header=page_data((cap/"page_000.bin").read_bytes(),0)
magic,start,end,qty,reason,_,fault,_=HEADER.unpack(header)
def page(n):
    return page_data((cap/f"page_{n:03}.bin").read_bytes(),n,epoch)[1]
def match(obj,filename):
    assert obj==load(cap/filename)
    return obj
diag=match(decode_start(page(259)+page(260),start,end,reason),"start_diagnostic.json")
mag=diag["magnetization"]
drive=match(decode_stationary_drive(page(264),start,mag["checks"]),"start_stationary_drive.json")
balance=match(decode_start_balance(page(273),start),"start_balance.json")
peak=match(decode_start_q(page(262),start,mag["checks"]),"start_quadrature.json")
common=match(decode_start_common_mode(page(272),start),"start_common_mode.json")
uv,vw=[decode_axis_sample(page(n),start) for n in (268,269)]
active=[r['data'] for r in map(json.loads,(run/"trial_events.jsonl").read_text().splitlines()) if r["event"]=="observation" and r["data"]["pwm"]]
assert active and all(s["bp_vbus_valid"] and s["bp_vbus_age_ms"]<300 for s in active)
bus=float(active[0]["bp_vdc"])
assert bus==317 and fault==16 and not diag["entered_run"] and not drive["iq_blocked_checks"] and not drive["polarity_response_tick"]
zeros=(*uv["used_offsets"],vw["used_offsets"][1],vw["used_offsets"][0])
boot.NEW=(2026112345,2026112346)
link,pwm=boot.bench(elf,zeros)
fw=link.fw
fw.call("R3_2_SwitchOnPWM",pwm)  # Cortex-M4 emulator, RAM-backed registers
fw.put(link.mc+25,4,"B")
top=fw.get(boot.TIM1+0x2c)
assert top==5312

def replay(d,q,shape):
    fw.put(fw.sym["air56_stationary_vd"],2918 if shape else d,"h")
    fw.put(fw.sym["air56_stationary_word"],(d<<16)|(q&65535))
    fw.put(fw.sym["air56_start_clamp_eighths"],8 if shape else 0,"B")
    fw.put(fw.sym["air56_start_carrier"],0,"B")
    regs=[]
    for _ in range(4):
        boot.conversion(link,pwm,lambda ch: (zeros[0],zeros[1]) if ch==(1,7) else (zeros[3],zeros[2]))
        regs.append(list(fw.words(boot.TIM1+0x34,4)))
    u,v,w=np.mean(np.array(regs)[:,:3],axis=0)*bus/top
    return dict(command_dq=[d,q],ccrs=regs,UV=u-v,WV=w-v,WU=w-u,Vd=(w-v)/math.sqrt(3),Vq=(2*u-v-w)/3)

center=replay(2918,0,False)
assert center['ccrs']==[uv['programmed_ccr']]*4 and uv['programmed_ccr']==vw['programmed_ccr']
frames=dict(centered=center,full_clamp_q_zero=replay(2918,0,True),
           at_Iq_peak=replay(peak['vd_at_peak_command_counts'],peak['vq_at_peak_command_counts'],True),
           last_computed=replay(balance['last_probe_vd_counts'],balance['last_probe_vq_counts'],True))
assert math.isclose(frames['full_clamp_q_zero']['WV'],center['WV'])
profile=load(stage/"AIR56B2_profile.json")['motor']
rs,rr=profile['Rs'],profile['Rr']
lm=1.5*profile['Lms']
ls,lr=lm+profile['Lls'],lm+profile['Llr']
Linv=np.linalg.inv([[ls,lm],[lm,lr]])
A=-np.diag([rs,rr])@Linv
dt=.002
rates,basis=np.linalg.eig(A)
transition=basis@np.diag(np.exp(rates*dt))@np.linalg.inv(basis)
input_gain=np.linalg.solve(A,(transition-np.eye(2))@np.array([1.,0.]))
def currents(voltage):
    flux=np.zeros(2); values=[]
    for v in voltage:
        flux=transition@flux+input_gain*v
        values.append(float((Linv@flux)[0]))
    return values
# First through penultimate update: the final diagnostic command precedes an immediate trip.
# Use two extremal filtered Id inputs to the actual integer voltage-slew law. No voltage
# history at this cadence was archived. Both ceilings are 2918 after the 60th check.
n=mag['checks']
ref=mag['id_counts']['reference']
first_cap=n-drive['at_unverified_cap_checks']+1
first_correction=n-balance['full_clamp_windows']
assert (n,first_cap,first_correction)==(112,60,92)
observed_min=round(drive['id_filtered_min_A']/AMP)
observed_max=round(drive['id_filtered_max_A']/AMP)
def increment(i,feedback):
    target=ref*min(i,30)//30
    return max(-65,min(65,int((target-feedback)/12)))
def scenario(id_feedback,corrected_q):
    vd=0
    voltages=[]; elapsed=[]
    for i in range(1,n):
        previous=vd
        vd=max(0,min(2918,vd+increment(i,id_feedback)))
        if i>=first_cap:vd=2918
        else:
            # Enforce the known cap arrival backwards as well as the forward slew rate.
            lo=2918-sum(increment(j,observed_min) for j in range(i+1,first_cap+1))
            hi=2917-sum(increment(j,observed_max) for j in range(i+1,first_cap))
            vd=max(lo,min(hi,vd))
        assert abs(vd-previous)<=65
        shaped=i>=first_correction
        q=corrected_q if shaped else 0
        d=vd if not q else vd-(q*q+vd-1)//vd
        v=replay(d,q,shaped)
        voltages.append(v['Vd']);elapsed.append(v)
    it=currents(voltages)
    return dict(controlled_ms=round(len(voltages)*dt*1000),mean_voltage={k:float(np.mean([x[k] for x in elapsed])) for k in ('UV','WV','WU','Vd','Vq')},
                end_Id_A=it[-1],max_Id_A=max(it),first_above_setpoint_ms=2*(next(i for i,x in enumerate(it) if x>=ref*AMP)+1))
scenarios={k:scenario(round(drive['id_filtered_'+field+'_A']/AMP),q)
           for k,field,q in [('lower_d','max',balance['min_probe_vq_counts']),('higher_d','min',0)]}

step=currents([center['Vd']]*25)
params=MotorParameters(rs,rr,profile['Lls'],lm,profile['inertia']/1e6,profile['friction']/1e6,1,1.35,.01)
state=MotorState()
for _ in range(8000):
    state,ia,ib=_step(params,state,0,-center['Vd'],0,.05/8000,True)
assert abs(-ib-step[-1])<.0001
# Nominal non-overlap time from BDTR, timer internal CKD=DIV2 at 170 MHz.
dtg=uv['bdtr'] & 255
assert dtg<128
dead=dtg*2/170e6; carrier=2*top/170e6
dt_line=2*bus*dead/carrier
measured=balance['last_probe_id_A']
result=dict(capture_sha256=sha(cap/'capture.bin'),emulated_elf_sha256=sha(elf),bus_sample_during_pwm_V=bus,
            timer_top=top,frames=frames,motor_WV_convention='first terminal minus second; positive d = (W-V)/sqrt(3) at fixed angle',
            profile=dict(Rs=rs,Rr=rr,Lm=lm,Ls=ls,Lr=lr,model_time_constants_ms=sorted(-1000/np.linalg.eigvals(A))),
            centered_ideal_step_from_zero=dict(Id_at_2ms=step[0],Id_at_10ms=step[4],Id_at_50ms=step[-1],
            mean_Id_endpoints_first_25_windows=float(np.mean(step)),independent_flux_integrator_at_50ms=-ib,dc_limit_A=center['Vd']/rs),
            start_scenarios_at_observed_weak_feedback=scenarios,entered_run=diag['entered_run'],stop_ms=end-start,
            last_direct_Id_A=measured,reference_A=ref*AMP,required_steady_Vd_at_reference=rs*ref*AMP,
            last_direct_Id_and_combined_Iq_norm_A=math.hypot(measured,balance['last_probe_iq_A']),
            measured_Id_resistive_component_V=rs*measured,modeled_timer_deadtime_us=1e6*dead,centered_adverse_line_deadtime_V=dt_line,
            centered_ideal_step_50ms_after_nominal_deadtime_A=currents([(center['WV']-dt_line)/math.sqrt(3)]*25)[-1],
            scope='Applied gate/terminal voltage and independent winding current were not recorded. Scenarios hold rotor still, start at zero flux, replay command at 317 V, ideal bridge. Endpoints use constrained approximations of the unlogged input histories. The last computed word is not proof it reached the gates. Deadtime illustration assumes continuous conduction and opposed current signs at centered PWM. No hardware access.')
(run/'winding_voltage_2346.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result,indent=2))
