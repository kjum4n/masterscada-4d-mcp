from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
def v(t,value,q='good'):return dict(source_ms=t,value=value,quality=q)
def result(r,f,timeout=200,gap=600):return a.feedback_edges(r,f,timeout,gap)
r=[v(100,False),v(200,True)]
def outcome(*f):return result(r,f)['events'][0]['outcome']
off=v(100,False)
assert outcome(off,v(200,True))=='within_timeout'
assert outcome(off,v(400,True))=='within_timeout'
assert outcome(off,v(401,True))=='late'
assert outcome(off,v(400,False))=='not_observed_by_deadline'
assert outcome(v(150,True),v(401,True))=='previously_matching'
assert outcome(off,v(399,False))=='insufficient_evidence'
for f in [[],[off],[v(200,True)],[off,v(900,True)],[off,v(210,True,'unknown')],
          [off,v(220,None),v(260,True)],[off,v(300,True),v(300,False)]]:
    assert outcome(*f)=='insufficient_evidence'
for bad in [v(200,True,'unknown'),v(200,None),v(800,True),v(200,1)]:
    got=result([off,bad],[])
    assert not got['events'] and got['skipped_reference_intervals']==1
both=r+[v(550,False)]
matched=result(both,[off,v(300,True),v(650,False)])
assert matched['counts']==dict(within_timeout=2) and matched['longest_observed_ms']==100
assert [x['target'] for x in matched['events']]==[True,False]
cut=result(r+[v(300,False)],[off,v(300,True)])
assert cut['events'][0]['outcome']=='window_cut'
assert result(r+[v(200,False)],[])['reference_edges']==0
repeated=[v(10*n,bool(n%2)) for n in range(1,55)]
many=result(repeated,repeated)
assert many['truncated'] and len(many['events'])==50 and many['counts']==dict(within_timeout=53)
with patch.object(a,'profile',return_value=dict(tags={'A':[1,'BOOL'],'B':[2,'BOOL'],'C':[3,'REAL']})),patch.object(a,'observe',side_effect=AssertionError):
    for args in [('A','A',10,1,5),('C','B',10,1,5),('A','B',10,10,5),('A','B',1,1,1001)]:
        try:a.feedback_review(*args)
        except a.ToolError:pass
        else:raise AssertionError(args)
print('PASS archived feedback timing, gaps, superseded edges, missing baseline, duplicates, caps and both directions')
