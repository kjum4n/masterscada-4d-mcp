from pathlib import Path
from unittest.mock import patch
from math import isclose,fsum
import sys,random
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
def row(t,v,q='good'):return dict(source_ms=t,value=v,quality=q)
def cells(points,kind='REAL',width=1000,gap=3000):
    return a.interval_cells(points,kind,0,2500,width,gap,kind!='BOOL')
line=cells([row(0,0),row(2500,2500)])
assert [c['time_mean'] for c in line]==[500,1500,2250]
assert [c['count'] for c in line]==[1,0,1] and [c['covered_ms'] for c in line]==[1000,1000,500]
assert all(c['complete'] for c in line) and line[1]['mean'] is None and line[1]['sum'] is None
assert line[0]['sum']==0 and line[2]['maximum']==2500
bounded=cells([row(0,False),row(1000,True),row(2000,False),row(2500,True)],'BOOL')
assert [c['on_ms'] for c in bounded]==[0,1000,0]
assert [c['rising_edges'] for c in bounded]==[None,1,1]
assert [c['count'] for c in bounded]==[1,1,2]
assert bounded[0]['first'] is False and bounded[-1]['last'] is True
bad=cells([row(0,3),row(500,None),row(1000,2),row(1000,4),row(1500,4,'unknown'),row(2500,7)])
assert [c['excluded'] for c in bad]==[1,3,0]
assert all(not c['covered_ms'] and c['time_mean'] is None for c in bad)
assert not any(c['covered_ms'] for c in cells([row(0,3),row(2500,3)],gap=2499))
rng=random.Random(710)
for kind in ['BOOL','REAL']:
    for _ in range(100):
        stamps=sorted(rng.choices(range(0,2501,25),k=rng.randrange(1,55)))
        points=[row(t, bool(rng.randrange(2)) if kind=='BOOL' else rng.uniform(-10,10),rng.choice(['good']*6+['unknown'])) for t in stamps]
        whole=a.period_totals(points,kind,0,2500,600,kind=='REAL')
        parts=cells(points,kind,rng.randrange(50,1001),600)
        assert sum(c['count']+c['excluded'] for c in parts)==len(points)
        assert sum(c['covered_ms'] for c in parts)==whole['covered_ms']
        if kind=='BOOL':
            for key in ['rising_edges','on_ms']:assert sum(c[key] or 0 for c in parts)==(whole[key] or 0)
        else:
            total=fsum(c['integral_per_hour_input'] or 0 for c in parts)
            assert isclose(total,whole['integral_per_hour_input'] or 0,abs_tol=1e-12)
with patch.object(a,'profile',return_value=dict(tags={'A':[1,'BOOL'],'B':[2,'INT'],'C':[3,'REAL']})),patch.object(a,'observe',side_effect=AssertionError):
    for tags,step,rates in [(['A'],0,[]),(['B'],100,[]),(['A','B','C'],1000,[]),(['D'],1000,[]),(['A'],1000,['A'])]:
        try:a.period_preview(tags,60,step,2000,rates)
        except a.ToolError:pass
        else:raise AssertionError('unsafe interval request')
print('PASS interval boundaries, split trapezoids, BOOL starts, unknown gaps and 200 partition invariants')