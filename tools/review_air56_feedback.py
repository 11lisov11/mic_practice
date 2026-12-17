"""Offline comparison of V/f voltage vectors, currents and reported thermal channel."""
import re
from hashlib import sha256
from pathlib import Path
import numpy as np,json,zipfile,struct
from read_air56_lso_capture import decode,page_data,AMP
ar=Path(__file__).resolve().parents[1]/'artifacts'
def read(p):
 with zipfile.ZipFile(p) as z:
  m,rows=decode(z.read("capture.bin"))
  body={int(n[5:8]):page_data(z.read(n),int(n[5:8]),m["start_ms"]&65535)[1] for n in z.namelist() if n.startswith('page_')}
  assert b"".join(body[i] for i in range(1+(len(rows)+1)//2))[:32+16*len(rows)]==z.read('capture.bin')
 return m,np.array(rows).reshape(-1,7),body
allp=sorted(ar.glob("air56*/*/*/capture_pages.zip"))

out=ar/'air56_feedback_review'
out.mkdir(exist_ok=True)
records=[]
commands={}
for path in allp:
    base=path.parents[1]
    m,rows,pages=read(path)
    if m['elapsed_ms']<1000:
        continue
    if (base/'hmi.log').exists():
        stats=re.findall(r'([\d:]{8}) STAT .*?pwm=(\d).*?vdc=([0-9.]+) bp_temp_c=([-0-9.]+)',
            (base/'hmi.log').read_text(encoding="utf-8",errors="replace"))
        stat=[float(t) for _,_,v,t in stats if float(v)>=310]
        source="high bus log, not synchronous" if not any(x[1]=='1' for x in stats) else "high bus log including PWM"
        native=int(base.parent.name[-4:])
    else:
        if (base/'samples.jsonl').exists():
            samples=[json.loads(line) for line in (base/'samples.jsonl').read_text().splitlines()]
        else:
            samples=json.loads((base/'samples.json').read_bytes())
        samples=[s.get('status',s.get('data',s)) for s in samples]
        run=[s for s in samples if s.get('pwm')==1 and s.get('bp_vdc',0)>310]
        native=run[0]['mc_fw_build']%10000
        stat=[s['bp_temp_c'] for s in run]
        source="PWM status"
    obs=[struct.unpack("<II5hH3f",pages[k]) for k in range(274,290) if k in pages]
    assert stat and obs and all(w[0]==m['start_ms'] for w in obs)
    def vector(a,b):
        return (a+1j*(a+2*b)/np.sqrt(3))*AMP
    mag=abs(vector(rows[:,1],rows[:,2]))
    v=np.array([(o[4]+1j*o[5])*o[7]/(32767*np.sqrt(3)) for o in obs])
    amps=np.array([abs(vector(o[2],o[3])) for o in obs])
    commands[native,len(obs),base.name]=(v,amps,[o[1] for o in obs])
    rec=dict(native=native,run=base.name,archive=sha256(path.read_bytes()).hexdigest(),
             duration_ms=m['elapsed_ms'],temperature_source=source,temp_indicated_C=[min(stat),max(stat)],
             median_vector_A=float(np.median(mag)),median_sampled_A=float(np.median(amps)),
             observed_voltage_command_V=float(np.median(abs(v))),observations=len(obs))
    print(native,rec['temp_indicated_C'],round(rec['median_vector_A'],3),base.name)
    records.append(rec)

def compare(a,b):
    v1,i1,t1=next(v for k,v in commands.items() if k[0]==a)
    v2,i2,t2=next(v for k,v in commands.items() if k[0]==b)
    n=min(len(t1),len(t2))
    assert t1[:n]==t2[:n]
    return dict(native=[a,b],n=n,max_vector_delta_V=float(max(abs(v1[:n]-v2[:n]))),
        median_command_V=[float(np.median(abs(x[:n]))) for x in (v1,v2)],
        median_current_A=[float(np.median(x[:n])) for x in (i1,i2)])
checks=[compare(1220,1222), compare(1604,1606)]
print(checks)
same={}
for name in ['Src/main.c','Src/mc_tasks.c','Src/stm32g4xx_mc_it.c','Inc/air56_st_lso_limits.h','Inc/power_stage_parameters.h','Src/mc_config.c']:
    a,b=[(ar/d/name).read_bytes() for d in ['air56_break_adc_timeline','air56_break_dma_entry']]
    assert a==b,name
    same[name]=sha256(a).hexdigest()
(out/'comparison.json').write_text(json.dumps(dict(records=records,matched=checks,same_files_1220_1222=same),indent=2))
