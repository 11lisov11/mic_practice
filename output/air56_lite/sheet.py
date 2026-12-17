from render import *
from snap import *
teal='#087d7e';gold='#efa830';light='#86a4b7'
def color(n):
    if n=='base':return navy
    if n=='stand':return orange
    if n=='sleeve':return teal
    if n.startswith('loc'):return '#49b4b1'
    if 'clip' in n:return gold
    return light
def sheet():
    img=Image.new('RGB',(1740,1260),white);d=ImageDraw.Draw(img)
    def label(x,y,t,size,c=navy,b=False):
        f=ImageFont.truetype('C:/Windows/Fonts/'+('segoeuib' if b else 'segoeui')+'.ttf',size)
        d.text((x,y),t,c,font=f,anchor='lt')
    def put(s,v,x,y,w,h):
        im=render(s,v,w,h);img.paste(im,(x+(w-im.width)//2,y+(h-im.height)//2))
    label(56,44,'PETG    /    Облегчённый стенд   ·   A1',52,navy,True)
    label(59,127,'АИР56Б2 на лапах   +   HLTNC 400 Вт      •      Сборка для проверки посадок без пуска',29)
    q=parts()
    items=[(s,color(n)) for n,s in q]
    put(items,(-7,-8,6),30,194,780,526)
    cut=sleeve().cut(box(0,-24,-1,26,48,50))
    put([(datum(cut),teal)],(-6,-3,-9),878,230,396,432)
    put([(datum(sleeve()),teal)],(9,-7,7),1310,250,367,396)
    label(65,758,'Крепление с печатными пальцами и чеками',28,navy,True)
    label(880,732,'S34 в разрезе',28,navy,True)
    label(880,776,'Перегородка 1,2 мм',23)
    label(1314,732,'Цельная муфта',28,navy,True)
    label(1314,776,'Ø11 и Ø14 мм',23)
    d.line((58,837,1680,837),'#bacbd6',2)
    for i,(tag,title,h) in enumerate([('A','Лапы АИР',16),('B','Стойка',22),('C','Фланец',22.5)]):
        x=60+i*420
        p=R(pin(h,tag),X,180)
        c=clip(tag).translate((0,0,-h-2.6))
        put([(p,light),(c,gold)],(4,1,1.9),x,866,320,219)
        label(x,1120,tag+'   /   '+title,27,navy,True)
        label(x,1171,'4 пальца и 4 чеки',23)
    put([(locator(2),teal)],(3,-7,5),1316,870,305,220)
    label(1314,1120,'L57   /   Вкладыш',27,navy,True)
    label(1314,1171,'4 шт. в пазы основания',23)
    img.save(ROOT/'overview.png')
if __name__=='__main__':sheet()



