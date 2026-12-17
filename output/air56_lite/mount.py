"""AIR56 foot frame and interchangeable mounting angles, millimetres.
Run with Python 3.12 + cadquery 2.8, trimesh 5, networkx.
Origin: AIR shaft shoulder projected on the top surface of the frame.
X along shaft from AIR to the other motor, Z up.
"""
from pathlib import Path
import math, json, zipfile
import cadquery as cq
import trimesh as tm
import numpy as np

ROOT=Path(__file__).resolve().parent
H=56.0
T=10.0
GAP=4.0  # HLTNC nominal shaft end spacing
FIT=0.40 # diametral FDM allowance
# flange, pilot, pattern, printed through hole, shaft dia, projection, body length
DATA={
 'HLTNC_400':(60,50,70/math.sqrt(2),5.6,14,30,123),
 'FL57':(56.4,38.1,47.14,5.3,8,21,81.5),
 'FL86':(85.85,73,69.6,5.7,14,37,110)}
FOOT=[(x,y) for x in (-107,-36) for y in (-45,45)]
POSTS=[(x,y) for x in (-45,-11) for y in (-68,68)]
Z=(0,0,1)
X=(1,0,0)
def box(x,y,z,dx,dy,dz,r=0,axis='Z'):
    b=cq.Workplane('XY').box(dx,dy,dz,centered=False)
    if r: b=b.edges('|'+axis).fillet(r)
    return b.val().translate((x,y,z))
def cyl(x,y,z,d,l,axis=X):
    return cq.Solid.makeCylinder(d/2,l,(x,y,z),axis)
def bed():
    # All top surfaces are coplanar on the print bed. Continuous rails
    # run from the feet to both shoes. Pin stations retain the full stack.
    side=[(-120,33),(63,33),(63,79),(-8,79),(-24,56),(-120,56)]
    rail=(cq.Workplane('XY',origin=(0,0,-10)).polyline(side).close()
          .extrude(10).edges('|Z').fillet(5).val())
    b=rail.fuse(rail.mirror('XZ'))
    for x in (-107,-36,47):
        tie=box(x-5,-38,-7,10,76,7)
        b=b.fuse(tie)
    b=b.clean()
    # Radiused corners at all six tie junctions.
    corners=[e for e in b.Edges() if e.BoundingBox().zlen>6.9 and abs(abs(e.Center().y)-33)<.01 and -114<e.Center().x<54]
    b=b.Solids()[0].fillet(2.2,corners)
    for x,y in FOOT:
        b=b.cut(cyl(x,y,-T-1,5.7,T+2,Z))
    for x,y in POSTS:
        cutter=cq.Workplane('XY',origin=(55+x,y,-T+2)).slot2D(32,12).extrude(T+2).val()
        bottom=(cq.Workplane('XY',origin=(55+x,y,-T)).slot2D(28.4,8.4)
                .workplane(offset=2).slot2D(30.6,10.6).loft().val())
        b=b.cut(cutter).cut(bottom)
    # Short supports, outside every insertion corridor of A and B clips.
    for sign in (-1,1):
        for x in (-107,-36):
            b=b.fuse(box(x-9,sign*36.5-3,-19,18,6,9,2))
        for x in (-90,-53):
            b=b.fuse(box(x-6,sign*51-4,-19,12,8,9,2))
        for x in (11,46):
            b=b.fuse(box(x-10,sign*52-6,-19,20,12,9,3))
    return b.clean()
def pattern(p):
    return [(y,H+z) for y in (-p/2,p/2) for z in (-p/2,p/2)]
def flange(part,key,t):
    _,boss,p,d,*_=DATA[key]
    part=part.cut(cyl(-t-1,0,H,boss+FIT,t+2))
    for y,z in pattern(p):
        part=part.cut(cyl(-t-1,y,z,d,t+2))
    return part.clean()
def coupon(key):
    a=DATA[key][0]+6
    return flange(box(-2,-a/2,H-a/2,2,a,a,4,'X'),key,2)
def angle(key):
    assert key=='HLTNC_400'
    # Face on bed. Local pads keep the original 15 mm grip at all four holes.
    a=box(-7.2,-40,19,7.2,80,74,9,'X')
    for y,z in pattern(DATA[key][2]):
        a=a.fuse(cyl(-15,y,z,17.2,9))
    # Rib to foot. Outer pad under each pin retains the 12 mm stack.
    for sign in (-1,1):
        def span(y1,y2):
            return y1 if sign==1 else -y2
        ear=box(-7.2,span(25,40),0,7.2,15,54)
        shoe=box(-56,span(33,79),0,56,46,12)
        # U section open toward AIR, no suspended bridge over the fork.
        shoe=shoe.cut(box(-68,span(41,57),-1,54,16,14,6))
        shoe=cq.Workplane(obj=shoe).edges('|Z and <X').fillet(2.5).val()
        # Tapered ribs retain section depth but reduce mass.
        rib=(cq.Workplane('XZ',origin=(0,span(33,40)+7,0))
              .polyline([(-56,8),(-56,14),(-8,81),(-5,81),(-5,8)]).close().extrude(7).val())
        a=a.fuse(ear,shoe,rib)
    a=flange(a.clean(),key,15)
    for x,y in POSTS:a=a.cut(cyl(x,y,-1,6.9,14,Z))
    return a.clean()
def on_bed(s):
    s=s.rotate((0,0,0),(0,1,0),90)
    b=s.BoundingBox()
    return s.translate((-b.xmin,-b.ymin,-b.zmin))
def mesh_export(s,name):
    assert s.isValid() and len(s.Solids())==1,name
    file=ROOT/'STL'/(name+'.stl')
    s.exportStl(str(file),tolerance=.018,angularTolerance=.09,relative=False)
    m=tm.load_mesh(file)
    assert m.is_volume and len(m.split(only_watertight=False))==1 and abs(m.bounds[0,2])<1e-5
    assert abs(m.volume/s.Volume()-1)<0.001
    checks[name]=dict(size_mm=m.extents.round(3).tolist(),volume_cm3=round(m.volume/1000,2),
                      triangles=len(m.faces),closed_single_solid=True)
    return m
def pack3mf(ms,name):
    objects=[];build=[]
    for i,(tag,m,x,y) in enumerate(ms,1):
        vv=''.join(f'<vertex x="{a+x:.6f}" y="{b+y:.6f}" z="{c:.6f}"/>' for a,b,c in m.vertices)
        ff=''.join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a,b,c in m.faces)
        objects.append(f'<object id="{i}" type="model" name="{tag}"><mesh><vertices>{vv}</vertices><triangles>{ff}</triangles></mesh></object>')
        build.append(f'<item objectid="{i}"/>')
    with zipfile.ZipFile(ROOT/(name+'.3mf'),'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr('3D/3dmodel.model','<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'+''.join(objects)+'</resources><build>'+''.join(build)+'</build></model>')
    reloaded=tm.load_scene(ROOT/(name+'.3mf'))
    assert len(reloaded.geometry)==len(ms)
    for mesh in reloaded.geometry.values(): assert mesh.is_volume






