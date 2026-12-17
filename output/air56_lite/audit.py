"""Audit exported solids, nominal swept envelopes, fit stack and clipped samples."""
from snap import *
import itertools
from pathlib import Path
import hashlib
def test():
    results={}
    q=parts()
    solids=cq.importers.importStep(str(ROOT/'CAD'/'HLTNC_400.step')).solids().vals()
    assert len(q)==len(solids)==31
    bodies={}
    for name,p in q:
        same=min(solids,key=lambda s:(p.Center()-s.Center()).Length)
        assert abs(same.Volume()-p.Volume())<.005 and (same.Center()-p.Center()).Length<.001,name
        bodies[name]=same
        solids.remove(same)
    count=0
    for (n,s),(m,g) in itertools.combinations(bodies.items(),2):
        assert separate(s,g),(n,m)
        count+=1
    results['STEP_pair_checks']=count
    wall=bodies['stand'];base=bodies['base'];s=bodies['sleeve']
    results['radial_to_flange_window']=round(s.distance(wall),5)
    assert abs(s.distance(wall)-8.2)<.0001
    # Ground radial distance at seated pins directly on B-reps (axial shoulder excluded).
    for k,r in zip('ABC',(1.5,2.2,1.5)):
        c=clip(k)
        gap=c.distance(cyl(0,0,-1,r*2,5,Z))
        assert abs(gap-.25)<1e-6,(k,gap)
        results[k+'_neck_radial_gap']=round(gap,6)
        for i in range(4):
            pinbody=bodies[k+'_pin'+str(i)]
            fork=bodies[k+'_clip'+str(i)]
            assert abs(fork.distance(pinbody)-.2)<.001
            if k!='C':
                assert abs(fork.distance(base)-.2)<.001
                assert abs(pinbody.BoundingBox().zmin+15.3)<1e-5
            else:
                assert abs(fork.distance(wall)-.2)<.001
    # Continuous axis-aligned bounding boxes of tabs. Own neck must flex the two tines.
    paths=0
    for n,g in bodies.items():
        if 'clip' not in n:continue
        side=np.sign(g.Center().y)
        travel={'A':51,'B':28,'C':-10}[n[0]]*side
        b=g.BoundingBox()
        sweep=box(b.xmin,b.ymin+min(0,travel),b.zmin,b.xlen,b.ylen+abs(travel),b.zlen)
        for m,obj in bodies.items():
            if m in [n,n.replace('clip','pin'),'sleeve']: continue
            assert separate(sweep,obj),(n,m)
        if n.startswith('C'):
            assert separate(sweep,cyl(26,0,H,14,31))
        paths+=1
    results['continuous_clip_corridors']=paths
    # Printed pin insertion direction. A pins preloaded into AIR feet before lowering.
    for n,item in bodies.items():
        if 'pin' not in n: continue
        x,y,z=item.Center().toTuple()
        if n[0]=='A':
            env=cyl(x,y,-15.3,5.1,21.3,Z)
            assert separate(env,base)
        elif n[0]=='B':
            env=cyl(x,y,-15.3,6.4,63,Z)
            cap=cyl(x,y,12,14,40,Z)
            for dst in (base,wall,bodies['loc'+n[-1]]):
                assert separate(env,dst) and separate(cap,dst)
        else:
            assert separate(cyl(36.7,y,z,5,64),wall)
            assert separate(cyl(64.5,y,z,8.4,35),cyl(64.5,0,H,60,115.5))
    # Gross envelope of coupling swept across bracket when approaching along X.
    passage=cyl(-32,0,H,34,83)
    for n,item in bodies.items():
        if n=='stand' or n.startswith('C_'):assert separate(passage,item),n
    # The moving shaft and key sweep a prism extending to the right of their final ends.
    for e in [29,30,31]:
        shaft=cyl(57-e,0,H,14,e+35)
        key=box(57-e,5,H-2.5,e+35,4,5)
        assert separate(shaft,s) and separate(key,s)
        # Extract first and second axial stop locations independently via parallel rays
        # through solid axial diaphragm at the center.
        stop=s.intersect(cyl(0,0,H,1,80)).BoundingBox()
        left=stop.xmin-23;right=57-e-stop.xmax
        assert min(left,right)>0 and abs(left+right+stop.xlen-(57-e-23))<1e-5
        results['shaft_'+str(e)]=dict(end_gap=57-e-23,left=round(left,3),right=round(right,3),
            net_free=round(left+right,3))
    assert separate(s,cyl(-12,0,H,11,35)) and separate(s,box(-12,4,H-2,35,3,4))
    # Comparing old annular stop at the critical radius (4.4..5.5) on the 31 mm shaft.
    old_stop=cyl(23.4,0,H,42,1.2).cut(cyl(23,0,H,8,2))
    overlap=old_stop.intersect(cyl(24,0,H,14,31)).Volume()
    assert overlap>0
    results['old_intersection_at_31_mm3']=round(overlap,3)
    results['locators']={}
    for L in (46,55,56,57,58,59,62):
        v=locator(L-55).translate((10,-68,-8))
        peg=vertical((L-45,-68),'B',12)[0]
        assert separate(v,base) and separate(peg,base) and separate(v,peg)
        results['locators'][L]=round(v.distance(peg),3)
    for h in range(4,13):
        a,b=vertical((-36,45),'A',h)
        assert separate(a,base) and abs(a.distance(b)-.2)<1e-5
    results['max_axial_nominal_slack_mm']=round(.5*(5.8-5.1+5.7-5.1+6.9-6.4+6.9-6.4+32-31.5),4)
    results['fit_scenario']={ 'target_gap_mm':4,'locator_rounding_mm':.5,'measurement_error_per_projection_mm':.2,'actual_L_deviation_after_alignment_mm':.4,'min_end_gap_mm':2.7,'max_web_mm':1.4,'net_free_min_mm':1.3}
    results['nominal_locating_play_check']={'min_end_gap_L57_E31':round(57-23-31-results['max_axial_nominal_slack_mm'],2),'nominal_web':1.2}
    (ROOT/'audit.json').write_text(json.dumps(results,indent=2))
    print(results,flush=True)
if __name__=='__main__':test()


