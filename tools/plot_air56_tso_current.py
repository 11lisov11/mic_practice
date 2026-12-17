"""Plot measured-channel differences from the local audit. No device I/O."""
import json
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

out = Path(__file__).resolve().parents[1]/"artifacts/air56_tso_current_review"
data = json.loads((out/"audit.json").read_bytes())
fig, (a,b) = plt.subplots(1,2,figsize=(12.6,5.8),gridspec_kw={"width_ratios":[1.52,1]})
fig.subplots_adjust(left=.075,right=.965,top=.75,bottom=.23,wspace=.31)
fig.patch.set_facecolor("#f6f8fb")
fig.text(.055,.907,"АИР56Б2    /    Что осталось от тока на 5 Гц",fontsize=21,weight="bold",color="#112944")
fig.text(.056,.846,"Разность двух измеренных фаз исключает одинаковую добавку на обоих входах АЦП.",fontsize=12,color="#324a60")
colors={"1204":"#005887","1208":"#00907d","1604":"#cc4e20","1606":"#a54b86","1608":"#778699"}
for ax in (a,b):
    ax.grid(axis="y",color="#dce4ec",lw=.8)
    ax.set_axisbelow(True)
    ax.spines[:].set_visible(False)
    ax.tick_params(length=0,pad=7,colors="#233950")
    ax.set_facecolor("#f6f8fb")
a.set_title("Оценка тока фазы по периодам, мА RMS",loc="left",pad=16,weight="bold",fontsize=12)
for k in ["1204","1208","1604"]:
    r=data["runs"][k]
    a.plot(range(1,10),r["per_period_mA"],"o-",label=k,color=colors[k],lw=2,ms=5)
a.set_ylim(0,305)
a.set_xticks(range(1,10))
a.set_xlabel("Период задания 5 Гц",labelpad=9)
a.legend(ncol=3,loc="center",frameon=False)
b.set_title("Разброс разности V−W, коды АЦП",loc="left",pad=16,weight="bold",fontsize=12)
names=list(colors)
values=[data["runs"][k]["pairs"]["VW"]["sigma_diff_adc"] for k in names[:-1]]+[data["attached"]["sigma_diff_adc"]]
bars=b.bar(names,values,color=list(colors.values()),width=.66)
b.bar_label(bars,labels=[f"{v:.1f}".replace(".",",") for v in values],padding=4,fontsize=10)
b.set_ylim(0,41)
b.set_xticks(range(5),["1204","1208","1604","1606\nразгон","1608\nШИМ выкл."])
fig.text(.056,.083,"Слева — отдельная оценка для каждого периода. По всем девяти периодам вместе получено 248, 245 и 15 мА.",fontsize=10,color="#24415c")
fig.text(.056,.043,"Справа — стандартное отклонение. У 1606 нет полки 5 Гц. На 1608 выполнено 512 чтений с подключённой STEVAL без J1 и J4.",fontsize=9.5,color="#455b6d")
fig.savefig(out/"direct_current.png",dpi=145)
