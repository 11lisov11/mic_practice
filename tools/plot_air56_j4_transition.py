"""Offline time plot of J4 observation; band edge is a bus reading, not the switch instant."""
from analyze_air56_j4_transition import RUN,read
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from datetime import datetime
import matplotlib.dates as mdates
from matplotlib.ticker import MultipleLocator

r=read(RUN)
x=[datetime.fromisoformat(i["local"]) for i in r]
bus=[i["hmi"]["bp_vdc"] for i in r]
pc2=[i["pc2"]*3300/65536 for i in r]
pairs=np.array([i["vw"] for i in r])
med=np.median(pairs,axis=1)
fig,axes=plt.subplots(3,1,figsize=(11,6.8),sharex=True)
fig.subplots_adjust(left=.12,right=.965,top=.81,bottom=.15,hspace=.22)
fig.patch.set_facecolor('#f6f8fb')
fig.text(.065,.92,"АИР56Б2   /   Отключение 15 В на J4",color="#112944",fontsize=19,weight="bold")
fig.text(.065,.865,"1607/1608     •     J1 отключён     •     ШИМ выключен     •     Время МСК",color="#324a60",fontsize=11)
fig.text(.065,.042,"Цветом выделены окна сравнения. Точный момент переключения не измерялся. PC2 рассчитан при опоре 3,3 В.",fontsize=10,color="#324a60")
for ax,label in zip(axes,["Шина, В","PC2, мВ","АЦП, коды"]):
    ax.set_facecolor("#f6f8fb")
    ax.grid(axis="y",color="#dce4ec",lw=.8)
    ax.spines[:].set_visible(False)
    ax.tick_params(length=0,pad=6,colors="#233950")
    ax.set_ylabel(label,labelpad=13,fontsize=11)
    ax.axvspan(x[0],x[19],color="#f9e4c4",alpha=.7)
    ax.axvspan(x[64],x[83],color="#c5eadd",alpha=.65)
    ax.set_xlim(x[0],x[-1])
axes[0].step(x,bus,where="post",color="#0e527b",lw=2)
axes[0].set_ylim(0,12)
axes[0].yaxis.set_major_locator(MultipleLocator(3))
axes[0].text(x[1],10.1,"J4 включён",color="#874318",fontsize=10)
axes[0].text(x[65],10.1,"J4 отключён",color="#086349",fontsize=10)
axes[1].plot(x,pc2,color="#0e527b",lw=1.35)
axes[1].set_ylim(514,519)
axes[1].yaxis.set_major_locator(MultipleLocator(1))
for k,(lab,color) in enumerate([("V","#994013"),("W","#007652")]):
    axes[2].plot(x,med[:,k],color=color,lw=1.2,label=lab)
axes[2].set_ylim(2061,2076)
axes[2].yaxis.set_major_locator(MultipleLocator(4))
axes[2].legend(ncol=2,loc="upper right",frameon=False,fontsize=10)
axes[2].xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4,maxticks=8))
axes[2].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S"))
fig.savefig(RUN/"j4.png",dpi=126)
