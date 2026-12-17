from PIL import Image,ImageDraw,ImageFont
from pathlib import Path
import math,json
root=Path(__file__).resolve().parent
cache=root.parent.parent/'tmp'/'a1lite'
bg='#f3f6f9';ink='#183449';muted='#3d5a70';teal='#007c74';gold='#976000';cyan='#04739d';line='#bfd0da';rust='#af450e'
paper=Image.new('RGB',(2500,1770),bg)
d=ImageDraw.Draw(paper)
def txt(x,y,s,size=32,c=ink,b=False,anc='lt'):
    f=ImageFont.truetype('C:/Windows/Fonts/'+('segoeuib' if b else 'segoeui')+'.ttf',size)
    d.text((x,y),s,c,font=f,anchor=anc)
def path(*p,c=muted,w=4):
    d.line(p,fill=c,width=w,joint='curve')
def arrow(x,y,a,b,c=teal,w=7,tip=21):
    r=math.hypot(a-x,b-y);u=(a-x)*tip/r;v=(b-y)*tip/r
    path((x,y),(a-u*.75,b-v*.75),c=c,w=w)
    d.polygon([(a,b),(a-u+.53*v,b-v-.53*u),(a-u-.53*v,b-v+.53*u)],fill=c)
def put(k,x,y,w,h):
    im=Image.open(cache/(k+'.png'));ow=im.width
    im.thumbnail((w,h),Image.Resampling.LANCZOS)
    x+=(w-im.width)//2;y+=(h-im.height)//2
    paper.paste(im,(x,y))
    mat=json.loads((cache/(k+'.json')).read_text())
    def project(p):
        return tuple(v+sum(a*b for a,b in zip(row,(*p,1)))*im.width/ow for row,v in zip(mat,[x,y]))
    return project
def point(p,c=ink):
    x,y=p;d.ellipse((x-10,y-10,x+10,y+10),c,'white',3)
def lead(p,q,r):
    path(p,q,r,w=8,c=bg);path(p,q,r,w=3,c=muted);point(p)
txt(68,46,'Как собрать стенд АИР56Б2',68,ink,True)
txt(2430,64,'PETG    /    ПРИМЕРКА БЕЗ ПИТАНИЯ',34,rust,True,'rt')
path((70,153),(2430,153),c=line,w=3)
p=put('mainview',70,196,1500,819)
txt(70,254,'АИР56Б2',38,ink,True)
txt(70,309,'На лапах',31,muted)
lead(p((-153,-27,95)),(232,384),(70,384))
txt(900,218,'Муфта S34',36,teal,True,'mt')
lead(p((16,-14,64)),(926,289),(800,289))
txt(1558,218,'HLTNC 400 Вт*',37,ink,True,'rt')
txt(1558,275,'Фланец 60 × 60 мм',30,muted,False,'rt')
lead(p((128,-18,86)),(1342,337),(1558,337))
lead(p((48,-35,50)),(1199,754),(1558,754))
txt(1558,769,'Стойка с рёбрами',32,rust,True,'rt')
lead(p((60,-71,-4)),(1240,927),(1558,927))
txt(1558,943,'Рама',32,ink,True,'rt')
path((1620,199),(1620,1008),c=line,w=3)
txt(1690,206,'Муфта в разрезе',42,ink,True)
txt(1690,262,'Совместите шпонки с пазами.',33,muted)
x0=1710;y0=513;sc=11.6
def rect(a,b,r,c):d.rectangle((x0+a*sc,y0-r*sc,x0+b*sc,y0+r*sc),c)
rect(3,51,17,teal);rect(2,24.4,5.7,bg);rect(25.6,52,7.2,bg)
rect(-2,0,12,muted);rect(0,23,5.5,'#c4d6e0');rect(27,57,7,'#c4d6e0');rect(54,58,14,muted)
txt(x0+13*sc,y0,'Ø11',36,ink,True,'mm');txt(x0+40*sc,y0,'Ø14',36,ink,True,'mm')
txt(x0+13*sc,y0-129,'АИР',30,'white',True,'mm');txt(x0+40*sc,y0-129,'HLTNC',30,'white',True,'mm')
txt(1688,728,'Чека входит в проточку',40,ink,True)
txt(1690,803,'Вставьте её сбоку',32,muted)
txt(1690,850,'открытым концом',32,muted)
txt(1690,897,'к пальцу.',32,muted)
pf=put('fork',2040,778,385,230)
def move(pr,a,b,ox=0,oy=0):
    x,y=pr(a);z,t=pr(b)
    arrow(x+ox,y+oy,z+ox,t+oy,bg,15,28)
    arrow(x+ox,y+oy,z+ox,t+oy,ink,8,22)
move(pf,(0,26,-22),(0,4,-22),0,-20)
path((70,1055),(2430,1055),c=line,w=3)
rows=[
('a6','Лапы АИР',['Вставьте 4 пальца A6','в лапы. Опустите АИР','на раму и поставьте','чеки A снизу.']),
('loc','Вкладыши L57',['Вложите 4 детали L57','в пазы рамы. Все стрелки','должны смотреть от АИР','к правому мотору.']),
('cf','Фланец мотора',['Прижмите фланец к стойке.','Вставьте 4 пальца C','со стороны мотора,','а чеки C со стороны АИР.']),
('slide','Соединение валов',['Наденьте S34 на вал АИР.','Подвиньте стойку вместе','с мотором к АИР. Введите','вал Ø14 в муфту.']),
('b','Стойка на раме',['Совместите отверстия.','Вставьте 4 пальца B','сверху через стойку и L57.','Снизу поставьте чеки B.'])]
for i,(k,title,lines) in enumerate(rows):
    x=62+i*480
    if i:path((x-24,1100),(x-24,1664),c=line,w=2)
    d.ellipse((x,1096,x+57,1153),ink)
    txt(x+28,1122,str(i+1),32,'white',True,'mm')
    txt(x+73,1103,title,35,ink,True)
    pr=put(k,x+6,1174,413,290)
    if i==0:move(pr,(-36,-45,16),(-36,-45,0),-35,0)
    if i==1:
        for xx in (10,44):move(pr,(xx,-68,18),(xx,-68,0))
    if i==2:move(pr,(124,-23,86),(69,-23,86),0,-20)
    if i==3:move(pr,(96,0,56),(54,0,56),0,-67)
    if i==4:move(pr,(46,-68,44),(46,-68,12),-46,0)
    for j,s in enumerate(lines):txt(x,1497+43*j,s,30,muted)
path((70,1685),(2430,1685),c=line,w=2)
txt(70,1710,'* Корпуса показаны условно. Проверьте размеры второго мотора и толщину лап АИР (для A6 — 6 мм).',30,muted)
txt(2430,1710,'Без болтов',30,teal,True,'rt')
paper.save(root.parent/'air56_A1'/'AIR56_Lite_assembly.png')
paper.resize((1500,1062),Image.Resampling.LANCZOS).save(cache/'proof.png')


