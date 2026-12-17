"""Парный модельный эксперимент. Запуск из корня mic_practice: python output/pvrve_2026/data/validation/experiment.py"""
import os,sys,math,csv,json,hashlib
from pathlib import Path
from dataclasses import replace,asdict
from random import Random
from concurrent.futures import ProcessPoolExecutor
os.environ['OPENBLAS_NUM_THREADS']='1'
os.environ['OMP_NUM_THREADS']='1'
src=Path('research/mic_ai_theory/snh_pwm/source').resolve()
sys.path.insert(0,str(src))
import tools.run_safe_neural_horizon_pwm_study as lab
out=Path(__file__).resolve().parent
motor,inv=lab._make_base_params()
label='safe_neural_horizon_pwm_h2'
cfg=lab._controller(label=label,base_motor=motor,inverter=inv,horizon=2,feedback_period=10).cfg
seeds=lab._paired_trial_seeds(seed=20261216,scenario='start_no_load',trials=60)
weights=(.025,'band300')
def trial(args):
    trial_id,weight=args
    seed=seeds[trial_id]
    actual=lab.randomized_motor_params(motor,Random(seed),rs_span=.1,rr_span=.1,lm_span=.1,j_span=.2,b_span=.2)
    log=[]
    enabled=[]
    orig=lab.step_inverter_schedule
    prev=0
    def record(model,schedule,inverter,load_torque_nm,**kwargs):
        nonlocal prev
        step=orig(model,schedule,inverter,load_torque_nm,**kwargs)
        changes=0
        for seg in schedule:
            if kwargs.get('pwm_enabled',True):
                changes+=lab.switch_events(prev,seg.vector_id)
            prev=seg.vector_id
        ref=lab._scenario_values('start_no_load',len(log),2000,2*math.pi*50/motor.p)[0]
        log.append((step.state.omega_m,abs(ref-step.state.omega_m),step.currents.stator_abs,changes))
        return step
    lab.step_inverter_schedule=record
    factory=lab._controller
    def controller(**kwargs):
        baseline=factory(**kwargs)
        assert baseline.cfg==cfg
        if isinstance(weight,str):
            first=cfg
            last=replace(cfg,switching_weight=float(weight[4:])/1000)
        else:
            first=last=replace(cfg,switching_weight=weight)
        class Scheduled(lab.SafeNeuralHorizonPwmController):
            def step(self,**params):
                self.cfg=last if len(log)>=400 and abs(params['omega_ref']-self.twin.state_hat.omega_m)<=2.0 else first
                enabled.append(int(self.cfg.switching_weight==.30))
                return super().step(**params)
        return Scheduled(motor,inv,baseline.gateway,first)
    lab._controller=controller
    try:
        row=lab.run_trial(label=label,base_motor=motor,inverter=inv,rng=Random(seed),steps=2000,horizon=2,feedback_period=10,scenario='start_no_load',real_params_override=actual)
    finally:
        lab.step_inverter_schedule=orig
        lab._controller=factory
    assert len(log)==2000 and sum(x[3] for x in log)==row['switch_events']
    assert abs(sum(x[1] for x in log)/2000-row['mean_abs_speed_error'])<1e-8
    assert row['randomized_rs_ohm']==actual.Rs and row['randomized_j_kg_m2']==actual.J
    row.update(high_steps=sum(enabled),trial=trial_id+1,seed=seed,weight=weight,B=actual.B)
    for name,i,t in [('ramp',0,400),('free',400,1000),('late',1000,2000)]:
        row[name+'_error']=sum(x[1] for x in log[i:t])/(t-i)
        row[name+'_changes']=sum(x[3] for x in log[i:t])
    return row,log
if __name__=='__main__':
    meta=dict(motor=asdict(motor),inverter=asdict(inv),controller=asdict(cfg),weights=weights,seeds=seeds,python=sys.version,sha256={p.relative_to(src).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in src.rglob('*.py')})
    (out/'model.json').write_text(json.dumps(meta,indent=2),encoding='utf8')
    with ProcessPoolExecutor(max_workers=8) as pool, (out/'trials.csv').open('w',newline='') as f, (out/'trace.csv').open('w',newline='') as g:
        trace=csv.writer(g)
        trace.writerow(['trial','weight','step','omega','error','current','switches'])
        for i,(r,log) in enumerate(pool.map(trial,[(k,w) for k in range(len(seeds)) for w in weights])):
            if not i:
                writer=csv.DictWriter(f,fieldnames=list(r))
                writer.writeheader()
            writer.writerow(r)
            trace.writerows((r['trial'],r['weight'],k+1,*v) for k,v in enumerate(log))
            f.flush()
            if i%15==0:print(i+1,round(r['mean_abs_speed_error'],3),r['switch_events'],flush=True)
