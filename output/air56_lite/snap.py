import mount
from mount import *
mount.checks={}
checks=mount.checks
Y=(0,1,0)
def datum(s):
    return s.rotate((0,0,0),Y,90).translate((3,0,H))
def trim(s):
    b=s.BoundingBox()
    return s.translate((-b.xmin,-b.ymin,-b.zmin))
def slot(s,end,z,h,r=1.8):
    d,b,y=((11.4,4.50,7.15+r),(14.4,5.50,9.15+r))[end]
    k=box(-b/2,0,z,b,y,h)
    k=cq.Workplane(obj=k).edges('|Z and >Y').fillet(r).val()
    return s.cut(cyl(0,0,z,d,h,Z)).cut(k).clean()

# One piece, central locating web thickness 1.2. No rotating fasteners.
def sleeve():
    q=cq.Workplane('XY').circle(17).extrude(48).edges('%Circle').chamfer(.8).val()
    q=slot(slot(q,0,-1,22.4),1,22.6,27)
    return q.clean()  # flat bridge instead of an unsupported annular lip
def gauge():
    q=slot(slot(cyl(0,0,0,26,48,Z),0,-1,24),1,22,27)
    return q.intersect(box(-14,.03,-1,28,14,50)).clean()
def pin(length,style):
    # Length from underside of head to back of substrate. Print head down.
    d,head,neck={'A':(5.1,10,3.),'B':(6.4,14,4.4),'C':(5.,8.4,3.),'D':(4.55,7.8,3.)}[style]
    s=cq.Workplane('XY',origin=(0,0,-3)).circle(head/2).extrude(3).edges('<Z').chamfer(.35).val()
    s=s.fuse(cyl(0,0,0,d,length-.25,Z)).fuse(cyl(0,0,length-.25,neck,3.05,Z))
    tip=cq.Workplane('XY',origin=(0,0,length+2.8)).circle(d/2).extrude(2.5).edges('>Z').chamfer(.45).edges('<Z').chamfer(.35).val()
    return s.fuse(tip).clean()
def clip(kind,tail=None,detent=.1,thick=2.4):
    # Neck at origin. Fork runs along Y, mouth at -Y, pull tab at +Y.
    w,n,end={'A':(9,3,44),'B':(14,4.4,21),'C':(8,3,8.5)}[kind]
    if tail: end=tail
    k=box(-w/2,-5,0,w,5+end,thick,1.15)
    p=n/2-detent
    span=10 if kind=='B' else 7 if kind=='A' else 5.5
    points=[(-p-1,-6),(p+1,-6),(p+1,-4.8),(p,-2.5),(p,-1.7),(n/2+.25,-1),
            (n/2+.25,1),(.85,3.55),(.85,span),(-.85,span),(-.85,3.55),(-n/2-.25,1),
            (-n/2-.25,-1),(-p,-1.7),(-p,-2.5),(-p-1,-4.8)]
    void=cq.Workplane('XY',origin=(0,0,-1)).polyline(points).close().extrude(5).val().fuse(cyl(0,span,-1,1.7,5,Z))
    k=k.cut(void).clean()
    if kind!='C' and end>=20:
        k=k.cut(cyl(0,end-4,-1,4,5,Z))
    return k.clean()
def R(s,axis,t):
    return s.rotate((0,0,0),axis,t)
def vertical(pos,style,h):
    x,y=pos
    peg=R(pin(h+10,style),X,180).translate((x,y,h))
    f=clip(style)
    if y<0:f=R(f,Z,180)
    return peg,f.translate((x,y,-12.6))
def horizontal(y,z,L=57,key='HLTNC_400'):
    t={'HLTNC_400':7.5,'FL57':7.5,'FL86':10}[key]
    peg=R(pin(15+t,'D' if key=='FL57' else 'C'),Y,-90).translate((L+t,y,z))
    f=clip('C')
    if y>0:f=R(f,Z,180)
    return peg,R(f,Y,-90).translate((L-15.2,y,z))
def locator(dx):
    p=cq.Workplane('XY').slot2D(31.5,11.5).extrude(7.6).val()
    p=p.cut(cyl(dx,0,-1,6.9,13,Z))
    # Shallow arrow points away from the AIR. No guessing which end has the offset.
    if dx:
        pts=[(-3.8,-1.),(0,-1.),(0,-2.4),(3.1,0),(0,2.4),(0,1.),(-3.8,1.)]
        cut=cq.Workplane('XY',origin=(-6.5 if dx>0 else 6.5,0,6.8)).polyline(pts).close().extrude(2).val()
        p=p.cut(cut)
    return p.clean()
def parts(key='HLTNC_400'):
    L=(27 if key=='HLTNC_400' else 25)+DATA[key][5]
    q=[('base',bed()),('stand',angle(key).translate((L,0,0)))]
    for i,pt in enumerate(FOOT):
        u,v=vertical(pt,'A',6)
        q.extend([('A_pin'+str(i),u),('A_clip'+str(i),v)])
    for i,(x,y) in enumerate(POSTS):
        q.append(('loc'+str(i),locator(L-55).translate((55+x,y,-8))))
        u,v=vertical((x+L,y),'B',12)
        q.extend([('B_pin'+str(i),u),('B_clip'+str(i),v)])
    for i,(y,z) in enumerate(pattern(DATA[key][2])):
        u,v=horizontal(y,z,L,key)
        q.extend([('C_pin'+str(i),u),('C_clip'+str(i),v)])
    if key=='HLTNC_400':q.append(('sleeve',datum(sleeve())))
    return q
def separate(s,g):
    a=s.BoundingBox();b=g.BoundingBox()
    if any(getattr(a,c+'max')<=getattr(b,c+'min')+1.e-6 or getattr(b,c+'max')<=getattr(a,c+'min')+1.e-6 for c in 'xyz'):return True
    return s.intersect(g).Volume()<1.e-5
def verify(key):
    q=parts(key)
    L=(27 if key=='HLTNC_400' else 25)+DATA[key][5]
    for i,(n,s) in enumerate(q):
        assert s.isValid() and len(s.Solids())==1,n
        for m,g in q[:i]:
            assert separate(s,g),(n,m,s.intersect(g).Volume())
    w,boss,p,d,sd,sl,bl=DATA[key]
    ft={'HLTNC_400':7.5,'FL57':7.5,'FL86':10}[key]
    plate=box(L,-w/2,H-w/2,ft,w,w)
    for y,z in pattern(p):
        plate=plate.cut(cyl(L-1,y,z,5 if key=='FL57' else 5.5,ft+2))
    fixtures=[cyl(0,0,H,11,23),cyl(L-sl,0,H,sd,sl),cyl(L-3,0,H,boss,3),plate]
    if key=='HLTNC_400':
        fixtures.extend([box(1,4,H-2,22,3,4),box(27,5,H-2.5,25,4,5),cyl(64.5,0,H,60,115.5)])
    for y in [-45,45]:
        ftpart=box(-116.5,y-11,0,90,22,6,3)
        for x in (-107,-36):ftpart=ftpart.cut(cyl(x,y,-1,5.8,8,Z))
        fixtures.append(ftpart)
    for n,s in q:
        for i,g in enumerate(fixtures):assert separate(s,g),(n,i)
    # Check tab insertion corridors. Neck snap interference analysed separately.
    for n,s in q:
        if 'clip' not in n:continue
        side=np.sign(s.Center().y)
        travel={'A':49,'B':26,'C':-10}[n[0]]
        for k in (.2,.4,.6,.8,1.):
            a=s.translate((0,side*k*travel,0))
            for m,g in q:
                if n==m or m==n.replace('clip','pin'):continue
                assert separate(a,g),('path',n,m,k)
            for i,g in enumerate(fixtures):assert separate(a,g),('path',n,i)
    checks['fit_'+key]=dict(L=L,assembly_parts=len(q),static_clearance=True,tab_path_5_steps=True,foot_thickness=6,flange_thickness=ft)
    ass=cq.Assembly(name=key+'_snap')
    for n,s in q:
        col=(.13,.28,.4) if n=='base' else (.92,.42,.12) if n=='stand' else (.11,.53,.52) if n=='sleeve' else (.87,.64,.19) if 'clip' in n else (.42,.58,.68)
        ass.add(s,name=n,color=cq.Color(*col))
    file=ROOT/'CAD'/(key+'.step')
    ass.export(str(file))
    re=cq.importers.importStep(str(file))
    assert re.val().isValid() and len(re.solids().vals())==len(q)
    print(key,'verified',flush=True)
def plate(filename,items):
    deck=[]
    for n,s,num,x,y,dist in items:
        m=mesh_export(trim(s),n)
        for i in range(num):
            deck.append((n+'_'+str(i+1),m,x+i*dist,y))
    pack3mf(deck,filename)
if __name__=='__main__':
    for f in ('STL','CAD','options'): (ROOT/f).mkdir(exist_ok=True)
    for k in ['HLTNC_400']: verify(k)
    # Approach from right, motor and bracket first, then insert upright pins.
    ass=parts()
    fixtures=[(n,g) for n,g in ass if n=='sleeve' or n.startswith('A_')]
    mobile=[(n,g) for n,g in ass if n=='stand' or n.startswith('C_')]
    mobile.extend([('shaft',cyl(27,0,H,14,30)),('key',box(27,5,H-2.5,25,4,5)),('pilot',cyl(54,0,H,50,3))])
    for dx in (30,25,20,15,10,5,2,1,.5):
        for tag,item in mobile:
            for n,g in fixtures:
                assert separate(g,item.translate((dx,0,0))),(tag,n,dx)
    checks['approach_9_steps']=True
    a=sleeve()
    a.exportStep(str(ROOT/'CAD'/'S34.step'))
    plate('03_S34',[('S34',a,1,0,0,0)])
    plate('01_base',[('base',R(bed(),X,180),1,0,0,0)])
    for k in ['HLTNC_400']:plate('02_'+k,[('stand_'+k,on_bed(angle(k)),1,0,0,0)])
    plate('00_check',[('ring11',slot(cyl(0,0,0,23,5,Z),0,-1,7),1,0,0,0),('ring14',slot(cyl(0,0,0,28,5,Z),1,-1,7),1,31,0,0),
         ('saddle',gauge(),1,68,0,0),('flange60',on_bed(coupon('HLTNC_400')),1,0,36,0),
         ('try_pin',pin(16,'A'),1,78,40,0),('try_clip',clip('A',16),1,78,58,0)])
    plate('04_PETG_pins',[('A6',pin(16,'A'),4,0,0,17),('A_fork',clip('A'),4,0,18,17),
        ('B',pin(22,'B'),4,73,0,21),('B_fork',clip('B'),4,73,21,21),
        ('C',pin(22.5,'C'),4,73,54,21),('C_fork',clip('C'),4,73,70,21)])
    plate('05_locators',[('L57',locator(2),4,0,0,37)])
    for length in (46,55,56,58,59,62):
        mesh_export(locator(length-55),'L'+str(length))
    for t in (4,5,7,8,9,10,11,12):
        mesh_export(trim(pin(10+t,'A')),'A'+str(t))
    for k,h,typ in [('FL57',7.5,'D'),('FL86',10,'C')]:
        mesh_export(trim(pin(15+h,typ)),'C_'+k)
        mesh_export(on_bed(coupon(k)),'flange_'+k)
    for kind in ('A','B','C'):
        mesh_export(trim(clip(kind,detent=0)),'loose_'+kind)
        for th in [2.2,2.6]:
            mesh_export(trim(clip(kind,thick=th)),kind+'_fork_'+str(th))
    trial=[]
    for i,(tag,l,d) in enumerate([('A',16,5.7),('B',22,6.9),('C',22.5,5.5)]):
        cup=cyl(0,0,0,d+5,l,Z).cut(cyl(0,0,-1,d,l+2,Z))
        trial.extend([('trial_'+tag,pin(l,tag),1,0,i*21,0),
                     ('test_stack_'+tag,cup,1,21,i*21,0),
                     ('trial_fork_'+tag,R(clip(tag),Z,90),1,42,i*21,0)])
    plate('00_Pins_check',trial)
    (ROOT/'checks.json').write_text(json.dumps(checks,indent=2))





