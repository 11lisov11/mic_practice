from sheet import *
import inspect, render as rr
from PIL import Image
# Orthographic projection metadata for leader lines
src=inspect.getsource(rr.render).replace("    return im","""    a=np.array(direction,dtype=float); a/=np.linalg.norm(a)
    right=np.cross([0,0,1.],a);right/=np.linalg.norm(right);down=np.cross(right,a)
    m=np.stack([right,down])*height/cam.GetParallelScale()
    t=np.array([width-xx.min(),height-yy.min()])-m@cam.GetFocalPoint()
    return im, (np.column_stack([m,t])*im.width/(xx.max()-xx.min()+1)).tolist()""")
exec(src)
cache=ROOT.parent.parent/'tmp'/'a1lite'
pincol='#24a2d8'
def col(n):return pincol if 'pin' in n else '#ffb71c' if 'clip' in n else '#16aea0' if n=='sleeve' or 'loc' in n else color(n)
q=dict(parts())
def save(k,items,view,w=720,h=610):
    im,m=render(items,view,w,h)
    im.save(cache/(k+'.png'));(cache/(k+'.json')).write_text(json.dumps(m))
def take(n,dx=0,dy=0,dz=0):return (q[n].translate((dx,dy,dz)),col(n))
air=[];servo=[]
steel='#8195a3';dark='#344557';lightsteel='#afc0ca';body='#617c92'
for y in [-45,45]:
    ft=box(-116.5,y-11,0,90,22,6,3)
    for x in (-107,-36):ft=ft.cut(cyl(x,y,-1,5.8,8,Z))
    air.extend([(ft,steel),(box(-95,y-4,6,48,8,32),body)])
for x,d,l,c in [(-190,102,36,dark),(-157,103,10,body),(-148,91,120,body),(-31,102,10,body),(-21,89,12,body),(-9,55,7,steel),(-2,25,2,black),(0,11,23,silver)]:
    air.append((cyl(x,0,H,d,l),c))
for i in range(32):
    air.append((box(-146,-1.25,99,113,2.5,10).rotate((0,0,H),(1,0,H),i*11.25),body))
for x in (-154,-187):air.append((cyl(x,0,H,105,3),black))
for y in [-32,32]:
    for z in [24,88]: air.append((cyl(-21,y,z,8,5),silver))
air.extend([(box(-123,-29,103,71,58,14,4),body),(box(-127,-35,117,80,70,31,6),body),
    (box(-129,-37,148,84,74,6,6),dark),(cyl(-87,-35,133,19,17,(0,-1,0)),black),(cyl(-87,-48,133,22,4,(0,-1,0)),dark)])
for x in (-120,-54):
    for y in (-29,29):air.append((cyl(x,y,154,6,1.5,Z),silver))
fl=box(57,-30,26,7.5,60,60,4,'X')
for y,z in pattern(DATA['HLTNC_400'][2]):fl=fl.cut(cyl(56,y,z,5.5,10))
servo.extend([(fl,lightsteel),(cyl(27,0,H,14,30),silver),(cyl(54,0,H,50,3),steel)])
for x,l,r,c in [(64.5,8,13,dark),(72.5,67.5,12,black),(140,6,10,dark),(146,31,11,black),(177,3,12,dark)]:
    servo.append((box(x,-30,26,l,60,60,r,'X'),c))
for x in (94,149):
    servo.extend([(box(x-10,-9,84,20,18,5,3),dark),(cyl(x,0,89,14,11,Z),black),(cyl(x,0,96,16,3,Z),steel)])
for z in [40,72]:servo.append((box(76,-30.25,z,60,1,1.3),dark))
save('mainview',[take(n) for n in q]+air+servo,(-3,-11,4.7),2800,1860)
# A preloaded foot, separate fork 
crop=box(-53,-59,-21,28,30,42)
save('a6',[(q['base'].intersect(crop),navy),(air[0][0].intersect(crop).translate((0,0,30)),steel),take('A_pin2',dz=30),take('A_clip2',dy=-13)],(-9,-5,4.5))
save('loc',[(q['base'].intersect(box(-10,-81,-21,72,29,25)),navy),take('loc0',dz=22),take('loc2',dz=22)],(0,-8,6))
save('cf', [take('stand')]+[(s.translate((32,0,0)),c) for s,c in servo[:3]]+[take('C_pin'+str(i),dx=65) for i in range(4)]+[take('C_clip'+str(i)) for i in range(4)],(-7,-11,6),980,800)
save('b', [(q['base'].intersect(box(26,-81,-21,37,29,24)),navy), (q['stand'].intersect(box(26,-81,-1,37,23,20)),orange),take('loc2'),take('B_pin2',dz=32),take('B_clip2',dy=-14)],(-8,-5,4))
save('slide',[take('sleeve'), (cyl(-18,0,H,11,41),silver),(cyl(-34,0,H,40,16),steel),(cyl(70,0,H,14,34),silver),(cyl(104,0,H,50,7),steel), (box(71,5,H-2.5,25,4,5),body)],(5,-11,4))

save('fork',[(R(pin(22,'B'),X,180),pincol),(clip('B').translate((0,11,-24.6)),'#ffb71c')],(8,-2,3))
save('a6',[(q['base'].intersect(crop),navy),(air[0][0].intersect(crop).translate((0,0,34)),steel),take('A_pin2',dz=34),take('A_clip2',dy=-24)],(-9,-5,4.5))
