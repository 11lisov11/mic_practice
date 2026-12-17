"""Сводка и рисунок статьи. Требуются numpy, pandas и matplotlib."""
from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
p=Path(__file__).resolve().parent
def read(name,kind='trials'):
    return pd.read_csv(p/name/(kind+'.csv'),dtype={'weight':str})
a=pd.concat([read('startup'),read('feedback')])
b=read('validation')
for df,n,methods in [(a,30,6),(b,60,2)]:
    assert len(df)==n*methods and df.seed.nunique()==n
    assert (df.groupby('trial')[['seed','randomized_rs_ohm','randomized_rr_ohm','randomized_j_kg_m2','randomized_lm_h','B']].nunique()==1).all().all()
    assert df.groupby('trial').weight.nunique().eq(methods).all()
assert set(a.seed).isdisjoint(b.seed)
for name in ['startup','feedback','validation']:
    raw=read(name,'trace')
    by=raw.groupby(['trial','weight'])
    tab=read(name).set_index(['trial','weight']).sort_index()
    assert by.size().eq(2000).all()
    assert np.allclose(by.switches.sum(),tab.switch_events)
    assert np.allclose(by.current.mean(),tab.mean_current_abs)
    assert np.allclose(by.error.mean(),tab.mean_abs_speed_error)
    ref=np.minimum(1,(raw.step-1)/400)*60*np.pi
    assert np.allclose(abs(raw.omega-ref),raw.error)
    if name=='validation':
        ramp=raw[raw.step<=400].groupby(['trial','step'])
        assert ramp[['switches','omega','current']].nunique().eq(1).all().all()
metrics=['switch_events','mean_abs_speed_error','mean_current_abs','late_error','late_changes','max_current_abs','high_steps']
for name,df in [('selection',a),('test',b)]:
    s=df.groupby('weight',sort=False)[metrics].mean()
    s.to_csv(p/(name+'.csv'),float_format='%.8f')
    print(s.to_string())
x,y=[v.sort_values('trial').reset_index(drop=True) for k,v in b.groupby('weight',sort=False)]
idx=np.random.default_rng(20261216).integers(0,60,(20000,60))
res=[]
for k in metrics:
    v=x[k].values
    d=y[k].values-v
    means=d[idx].mean(axis=1)
    res.append([k,v.mean(),y[k].mean(),sum(d<0),d.mean(),*np.quantile(means,[.025,.975]),*( [100*d.mean()/v.mean(),*np.quantile(100*means/v[idx].mean(axis=1),[.025,.975])] if v.mean() else [None]*3)])
stats=pd.DataFrame(res,columns=['metric','baseline','rule','lower_count','diff','ci_low','ci_high','diff_pct','pct_low','pct_high'])
stats.to_csv(p/'paired.csv',index=False,float_format='%.8f')
print(stats.to_string(index=False))
dx=y.switch_events-x.switch_events
dy=y.mean_abs_speed_error-x.mean_abs_speed_error
plt.rcParams.update({'font.family':'Times New Roman','font.size':13,'axes.edgecolor':'#44505c','axes.labelcolor':'#101d2d','xtick.color':'#122334','ytick.color':'#122334'})
fig,ax=plt.subplots(figsize=(6.47,3.04),dpi=360)
fig.subplots_adjust(left=.1,bottom=.235,right=.985,top=.88)
ax.set(xlim=(-1690,390),ylim=(0,2.38),xticks=[-1600,-1200,-800,-400,0,300],yticks=[0,.5,1,1.5,2])
ax.grid(axis='y',color='#d3d9dc',lw=.58)
ax.set_axisbelow(True)
ax.spines[['top','right']].set_visible(False)
ax.axvline(0,color='#414953',lw=1,ls='--')
ax.yaxis.set_major_formatter(FuncFormatter(lambda x,pos:f'{x:g}'.replace('.',',')))
for mask,clr,marker in [(dx<0,'#14546b','o'),(dx>=0,'#ac421b','^')]:
    ax.scatter(dx[mask],dy[mask],s=32 if marker=='o' else 43,facecolor=clr,edgecolors='white',linewidths=.55,marker=marker,zorder=3)
ax.text(-1650,2.13,'Меньше коммутаций (55 пар)',fontsize=12,color='#12455a')
ax.text(190,.17,'Больше\n(5 пар)',ha='center',color='#8c310e',fontsize=11.5)
ax.text(0,1.035,'Прирост средней абсолютной ошибки скорости, рад/с',transform=ax.transAxes,fontsize=13.2,va='bottom')
ax.set_xlabel('Изменение числа коммутаций за пуск',labelpad=3,fontsize=13.5)
fig.savefig(p/'pairs.png',dpi=360)
