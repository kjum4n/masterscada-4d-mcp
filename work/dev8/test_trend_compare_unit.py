from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
def row(t,x,q='good'):return dict(source_ms=t,value=x,quality=q)
def compare(xs,ys,gain=1,bias=0,band=0,minimum=3):
    return a.paired_trends(xs,ys,gain,bias,band,minimum)
xs=[row(t,t) for t in range(20)]
ys=[row(t,0.25*t+1) for t in range(20)]
valid=compare(xs,ys,0.25,1)
assert valid['verdict']=='within_tolerance' and valid['paired']==20 and valid['peak_absolute_error']==0
bad=compare(xs,ys,0.25,-1)
assert bad['verdict']=='deviation' and bad['more'] and len(bad['examples'])==10 and bad['outside']==20
assert bad['examples'][0]['residual']==2 and bad['first_pair_ms']==0 and bad['last_pair_ms']==19
assert compare(xs,ys,0.25,-1,2)['verdict']=='within_tolerance'
assert compare([],[])['verdict']=='insufficient_pairs'
assert compare([row(2,0.1)],[row(2,0.3)],3,minimum=1)['verdict']=='within_tolerance'
assert compare([row(1,2)],[row(1,-1)],-0.5)['verdict']=='insufficient_pairs'
sparse=compare([row(1,2)],[row(1,-1)],-1)
assert sparse['verdict']=='deviation' and not sparse['minimum_met']
left=xs[:7]+[row(0,1)]
right=[row(0,0),row(2,None),row(3,3,'unknown'),row(4,4,'nonzero'),row(5,1e40),row(6,6),row(7,7)]
r=compare(left,right)
assert r['paired']==1 and r['timestamps']==8 and r['verdict']=='insufficient_pairs'
assert r['skipped_timestamps']==dict(duplicate=1,missing_measured=1,missing_reference=1,invalid_sample=3,outside_numeric_range=1)
assert compare(xs,[row(t+30,t) for t in range(20)])['paired']==0
assert compare([row(1,2**55)],[row(1,2**55+1)])['peak_absolute_error']==1
with patch.object(a,'profile',return_value=dict(tags={'A':[1,'BOOL'],'B':[2,'REAL'],'C':[3,'INT']})),patch.object(a,'observe',side_effect=AssertionError):
    for args in [('B','A',1,0,0,2,1),('C','C',1,0,0,2,1),('X','B',1,0,0,2,1),
                 ('B','C',0,0,0,2,1),('B','C',1,0,-1,2,1),('B','C',1,float('nan'),0,2,1),
                 ('B','C',1,0,1,301,1),('B','C',1,0,1,1,0),('B','C',True,0,1,1,1)]:
        try:a.trend_compare(*args)
        except a.ToolError:pass
        else:raise AssertionError('invalid comparison reached the archive')
print('PASS exact pairs, absolute tolerances, duplicate and missing timestamps, partial coverage and validation')