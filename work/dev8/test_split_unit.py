"""Compare a streaming split with an independent unit-tick quadrature oracle."""
from client import entry
from random import Random
from math import isclose
import sys
sys.path.insert(0,str(entry.parent))
import archive_duty as duty

def oracle(series,gaps,limit,mid,method):
    for (a,x),(b,y) in zip(series,series[1:]):
        if a<=mid<b and x is not None and y is not None and b-a<=limit and not any(lo<=b and hi>=a for lo,hi in gaps):
            return x if method=='step' else x+(y-x)*(mid-a)/(b-a)
    return None
rnd=Random(512)
for n in range(200):
    rate=[(t,rnd.choice([None,-4,0,1,6,8])) for t in sorted(rnd.sample(range(-4,39),rnd.randrange(18)))]
    state=[(t,rnd.choice([True,False,None])) for t in sorted(rnd.sample(range(-4,39),rnd.randrange(18)))]
    rg=[(10,11)] if n%3 else []
    sg=[(19,22)] if n%5 else []
    for method in ('step','linear'):
        r=duty.spans(rate,rg,0,35,8)
        s=duty.spans(state,sg,0,35,10)
        proof=duty.integrate_pair(r,s,0,35,method,'second')
        cases={'active':[],'inactive':[],'unknown':[]}
        for t in range(35):
            v=oracle(rate,rg,8,t+0.5,method)
            x=oracle(state,sg,10,t+0.5,'step')
            cases[{True:'active',False:'inactive',None:'unknown'}[x]].append(v)
        for key,values in cases.items():
            bucket=proof['by_state'][key]
            assert bucket['duration_ms']==len(values)/10000
            assert bucket['rate_unknown_ms']==values.count(None)/10000
            if all(x is None for x in values):assert bucket['amount'] is None
            else:assert isclose(bucket['amount'],sum(x or 0 for x in values)/10**7,abs_tol=1e-16)
print('PASS 400 asynchronous step and linear splits with gaps, clipping and signed flow')
