from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
def row(t,v,q='good'):
    return dict(source_ms=t,value=v,quality=q)
points=[row(10,8),row(20,7),row(30,5),row(40,10),row(50,6),row(60,4),
    row(70,9),row(100,11),row(110,3,'unknown'),row(120,8),row(130,4),row(130,9),row(140,7),row(150,12)]
result=a.excursions(points,'high',8,5,15,0)
assert result['total']==6 and result['last_sample_state']=='active'
assert [x['end_reason'] for x in result['periods']]==['reset','reset','gap','invalid_sample','duplicate_time','window_end']
assert result['periods'][0]['start_uncertain'] and not result['periods'][1]['start_uncertain']
assert result['periods'][1]['clear_ms']==60 and result['periods'][1]['observed_span_ms']==10
assert result['rejected_samples']==3 and result['gaps']==1
low=[dict(x,value=-x['value']) for x in points]
result=a.excursions(low,'low',-8,-5,15,1)
assert result['matched']==2 and result['periods'][1]['extreme']==-10
assert a.excursions([],'low',1,2,5,0)['last_sample_state']=='unknown'
items=[row(t,t%2) for t in range(120)]
assert a.excursions(items,'low',0,1,1,0)['truncated']
with patch.object(a,'profile',return_value={'tags':{'A':[1,'REAL']}}):
    for d,t,r in [('low',9,4),('high',8,8),('high',float('inf'),8)]:
        try:a.threshold_review('A',d,t,r,5,10,0)
        except a.ToolError:pass
        else:raise AssertionError('invalid threshold pair')
print('PASS high and low hysteresis, uncertain starts, reset, gaps, quality, duplicates, filtering and bounds')
