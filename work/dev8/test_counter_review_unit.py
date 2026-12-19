from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
def sample(t,v,q='good'):return dict(source_ms=t,value=v,quality=q)
def check(points,modulus=None,rate=None,max_gap=1500):
    result=a.counter_intervals(points,1000,5000,max_gap,modulus,rate)
    assert result['covered_ms']+result['uncovered_ms']==4000
    return result
points=[sample(1000,90),sample(2000,99),sample(3000,3),sample(4000,10),sample(5000,10)]
normal=check(points)
assert normal['accepted_increase']==16 and not normal['complete'] and normal['excluded']==dict(decrease=1)
wrap=check(points,100,10)
assert wrap['excluded']==dict(possible_rollover=1) and wrap['accepted_increase']==16
assert wrap['issues'][0]['possible_single_wrap_delta']==4 and wrap['covered_ms']==3000
assert check(points,100,3)['excluded']==dict(decrease=1,rate_exceeded=2)
assert check(points,100,100)['excluded']==dict(ambiguous_wrap_count=4)
assert check(points,99,10)['excluded']['outside_range']==2
assert check(points,max_gap=900)['accepted_increase'] is None
assert check([sample(1000,v) for v in [1,2]]+[sample(2000,5)])['excluded']==dict(duplicate_time=2)
assert check([sample(1000,-1),sample(2000,1)])['excluded']==dict(outside_range=1)
for bad in [sample(2000,2,'nonzero'),sample(2000,2,'unknown'),sample(2000,None)]:
    assert check([sample(1000,1),bad,sample(3000,3)])['excluded']==dict(invalid_sample=2)
assert check([])['accepted_increase'] is None
zero=check([sample(i,2) for i in range(1000,5001,1000)])
assert zero['accepted_increase']==0 and zero['complete']
many=check([sample(1000+i,100-i) for i in range(100)])
assert many['truncated'] and len(many['issues'])==50 and many['excluded']['decrease']==99
with patch.object(a,'profile',return_value=dict(tags={'A':[1,'BOOL'],'B':[2,'REAL']})),patch.object(a,'observe',side_effect=AssertionError):
    for args in [('A',10,1000,None,None),('B',10,500,100,None),('B',1,1,0,100),('B',1,1,None,0)]:
        try:a.counter_review(*args)
        except a.ToolError:pass
        else:raise AssertionError(args)
print('PASS counter limits, conditional wrap, excluded decreases, gaps, quality, stagnant data and unknown totals')
