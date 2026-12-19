from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as api
def row(t,n,q='good'):
    return dict(source_ms=t,value=n,quality=q)
def calc(data,kind='REAL',rate=True):
    return api.period_totals(data,kind,0,10000,2000,rate)
data=[row(0,0),row(1000,7200),row(3000,0),row(4000,0,'unknown'),row(5000,-1),row(9000,8)]
r=calc(data)
assert r['covered_ms']==3000 and r['time_mean']==3600 and r['integral_per_hour_input']==3
assert r['excluded_ms']==dict(edges=1000,gaps=4000,duplicates=0,invalid=2000)
r=calc([row(0,False),row(1000,True),row(3000,False),row(4000,False),row(4000,True),row(5000,True)],'BOOL',False)
assert r['covered_ms']==3000 and r['off_ms']==1000 and r['on_ms']==2000
assert r['rising_edges']==r['falling_edges']==1 and r['excluded_ms']['duplicates']==2000
assert calc([])['integral_per_hour_input'] is None and calc([row(5000,10)])['time_mean'] is None
r=calc([row(i,0) for i in range(0,10001,1000)],rate=False)
assert r['complete'] and r['time_mean']==0 and 'integral_per_hour_input' not in r
r=calc([row(0,2),row(500,None),row(1000,0,'nonzero'),row(2000,3)])
assert r['excluded_ms']['invalid']==2000 and not r['coverage']
with patch.object(api,'profile',return_value={'tags':{'A':[1,'BOOL'],'B':[2,'REAL']}}):
    for rates in [['A'],['B','B'],['C']]:
        try:api.archive_totals(['A','B'],5,1000,rates)
        except api.ToolError:pass
        else:raise AssertionError('invalid rate selection')
print('PASS numeric trapezoids, duty estimates, edge coverage, invalid points, duplicates, gaps and zero totals')
