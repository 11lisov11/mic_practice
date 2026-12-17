"""Longitudinal section, nominal dimensions in millimetres."""
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle,Polygon
from pathlib import Path
navy='#183348';teal='#107b77';amber='#c76216';dark='#405d72';stroke='#9eb3bd'
fig=plt.figure(figsize=(14,7),facecolor='#f6f9fa')
def title(x,y,t,size=13,c=navy,b=False):
    fig.text(x,y,t,fontsize=size,color=c,fontweight='bold' if b else 'normal')
title(.044,.91,'S42   /   Проверка осевого зазора',23,navy,True)
title(.045,.852,'АИР56Б2  ·  HLTNC 400 Вт     /     Вкладыши L57     /     Размеры в миллиметрах',13)
ax=fig.add_axes([.036,.11,.62,.68])
ax.set_xlim(-8,66);ax.set_ylim(-33,34);ax.set_aspect('equal');ax.axis('off')
def box(x,y,w,h,c):ax.add_patch(Rectangle((x,y),w,h,facecolor=c))
def txt(x,y,s,c=navy,sz=12):ax.text(x,y,s,color=c,fontsize=sz,va='center',ha='center',fontweight='bold')
for y in [1,-1]:
    ax.add_patch(Polygon([(3,y*5.7),(24.4,y*5.7),(24.4,0),(25.6,0),(25.6,y*7.2),(51,y*7.2),(51,y*20.2),(50.2,y*21),(3.8,y*21),(3,y*20.2)],facecolor=teal))
box(-4,-13,4,26,dark);box(0,-5.5,23,11,'#ccdee8')
box(57,-28,4,56,amber);box(54,-25,3,50,'#f3a761');box(27,-7,30,14,'#f8d7b6')
ax.plot([-5,62],[0,0],lw=.9,c=navy,ls='-.')
txt(13.5,14,'Ø11,4','white');txt(39,14,'Ø14,4','white')
txt(13.5,-13,'Глубина 21,4','white',11);txt(39,-13,'Глубина 25,4','white',11)
def dim(a,b,y,ya,yb,s):
    for x,z in [(a,ya),(b,yb)]:ax.plot([x,x],[z,y],lw=.85,c=stroke)
    ax.annotate('',(a,y),(b,y),arrowprops=dict(arrowstyle='<->',lw=1.15,color=navy,shrinkA=0,shrinkB=0))
    ax.text((a+b)/2,y,s,ha='center',va='center',color=navy,fontweight='bold',fontsize=12,bbox=dict(facecolor='#f6f9fa',edgecolor='none',pad=2))
dim(0,57,31,13,28,'57');dim(3,51,25,21,21,'48');dim(0,23,-28,-13,-21,'23');dim(27,57,-28,-21,-28,'30')
txt(11,2.4,'Вал Ø11',navy,10);txt(41,2.7,'Вал Ø14',navy,10)
txt(25,-28,'4',amber,12)
title(.64,.74,'Между торцами валов',16,navy,True)
title(.64,.683,'4,0 = 1,4 + 1,2 + 1,4',19,teal,True)
title(.64,.618,'Зазоры показаны для муфты,',12)
title(.64,.576,'выставленной по центру.',12)
title(.64,.509,'Перегородка занимает 1,2 мм.',12)
title(.64,.468,'Свободно суммарно 2,8 мм.',12)
title(.64,.37,'Выбор вкладышей',16,navy,True)
title(.64,.308,'L = вылет АИР + вылет HLTNC + 4',12,navy,True)
title(.64,.242,'Стрелки всех четырёх вкладышей',12)
title(.64,.2,'направить от АИР к стойке.',12)
title(.045,.046,'Сечение вне шпоночных пазов. Проверять без подачи питания. Вкладыши задают положение с учётом люфта.',11,dark)
fig.savefig(Path(__file__).with_name('fit.png'),dpi=120)


