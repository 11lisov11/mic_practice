"""Plot measured duty, vector frequency and the first SD event from the raw capture."""
import sys
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from analyze_air56_saleae_ramp import process

def draw(d):
    e,rate,t,b,table,res=process(d)
    dark="#152d42"
    teal="#007969"
    red="#bc382f"
    blue="#125fbc"
    amber="#ba6500"
    plt.rcParams.update({"font.family":"DejaVu Sans","font.size":11,"axes.labelcolor":dark,
                         "text.color":dark,"xtick.color":dark,"ytick.color":dark,"axes.spines.top":False,
                         "axes.spines.right":False,"axes.spines.left":False,"axes.edgecolor":"#b3c0cc"})
    fig=plt.figure(figsize=(14,9),facecolor="white")
    g=fig.add_gridspec(2,2,left=.078,right=.966,top=.81,bottom=.115,hspace=.52,wspace=.24)
    fig.text(.055,.939,"АИР56Б2    /    ШИМ при разгоне V/f до 5 Гц",fontsize=23,weight=700)
    fig.text(.057,.888,"Nucleo G431  ·  тест из ОЗУ с функциями 1608  ·  STEVAL отсоединён  ·  Saleae 12 Мвыб/с  ·  16.12.2026",fontsize=13)
    a,c,h,s=[fig.add_subplot(g[i,j]) for i,j in [(0,0),(0,1),(1,0),(1,1)]]
    for ax in [a,c,h,s]:
        ax.grid(axis="y",color="#e4ebf0")
        ax.tick_params(length=0,pad=6)
        ax.set_axisbelow(True)
    def title(ax,text):
        ax.set_title(text,loc="left",weight=700,pad=14,fontsize=14)
    title(a,"Частота электрического вектора, Гц")
    a.plot(table[:,0],table[:,1],lw=3.5,color="#9ba9b7",label="Задание 1608")
    z=b[0]+1j*(b[1]-b[2])/np.sqrt(3)
    ts=[]; freq=[]
    for i in range(12000,len(z)-1600,800):
        idx=slice(i-1600,i+1600)
        ts.append(t[i])
        freq.append(np.polyfit(t[idx],np.unwrap(np.angle(z[idx])),1)[0]/(2*np.pi))
    a.plot(ts,freq,color=teal,lw=1.6,marker="o",ms=3,label="По фронтам ШИМ")
    a.legend(frameon=False,loc="upper left")
    a.set(xlim=(0,4),ylim=(-.15,5.45),xlabel="Время от начала ШИМ, с")
    a.text(3.47,4.32,"4,9998 Гц",ha="center",color=teal,weight=700)
    title(c,"Амплитуда модуляции, % от периода")
    c.plot(table[:,0],100*table[:,2]/320,lw=4,color="#aab9c5",label="Задание 1608")
    c.plot(table[:,0],100*table[:,3]/320,lw=1.8,color=blue,label="Измерено, окно 10 мс")
    c.set(xlim=(0,4),ylim=(-.15,5.1),xlabel="Время от начала ШИМ, с")
    c.legend(frameon=False,loc="upper left")
    title(h,"Фазные составляющие заполнения, %")
    sel=(t>=3.2)&(t<=3.404)
    for v,l,col in zip(b,["U","V","W"],[teal,blue,amber]):
        h.plot((t[sel]-3.2)*1000,100*v[sel],color=col,lw=1.4,label=l)
    h.set(xlim=(0,200),ylim=(-5.8,7.4),xlabel="Время от 3,2 с, мс")
    h.legend(ncol=3,loc="upper center",frameon=False,borderaxespad=.05)
    title(s,"Первый провал SD на спаде UH, VH, WH")
    for x,offset,label,col in zip(e,[6,3,5,2,4,1,0],["UH","UL","VH","VL","WH","WL","SD"],
                                  [teal,teal,blue,blue,amber,amber,red]):
        w=(x-e[6][0])*1e6/rate
        q=np.r_[-.6,w[(w>=-.6)&(w<=2.1)],2.1]
        y=(np.searchsorted(w,q,side="right")+(label=="SD"))%2
        s.step(q,offset+.68*y,where="post",lw=2,color=col)
    s.axvspan(0,1e6/rate,color=red,alpha=.12)
    s.set(yticks=np.arange(7)+.33,yticklabels=["SD","WL","VL","UL","WH","VH","UH"],
          xlim=(-.6,2.1),ylim=(-.2,7.1),xlabel="Время от спада, мкс")
    s.text(.15,.16,"1 отсчёт",color=red,weight=700)
    fig.text(.055,.033,"Частота оценена в окнах 200 мс с 0,75 с. При малой глубине модуляции угол вектора определяется неточно.  D6 — цифровой вход.",fontsize=10,color="#47596a")
    fig.savefig(d/"saleae_ramp.png",dpi=145)
    plt.close(fig)

if __name__=="__main__":
    draw(Path(sys.argv[1]))
