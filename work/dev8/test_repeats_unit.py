from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
now=int(a.datetime.now(a.timezone.utc).timestamp()*1000)-10000
def event(t,start=None,label='A',priority=4):
    return [False,label,priority,now+t,now+(t if start is None else start),False,1 if start is None else 2]
def check(rows,summary=False,partial=False):
    pages=[dict(recs=rows[i:i+2],hasMore=i+2<len(rows),continuationPoint='key'+str(i)) for i in range(0,len(rows),2)]
    with patch.object(a,'profile',return_value={}),patch.object(a,'observe',side_effect=lambda p,k,q:q({})),patch.object(a,'post',side_effect=pages):
        return a.alarm_history(seconds=60,limit=2,pages=1 if partial else 8,summary=summary,repeats=None if summary else (1000,2 if partial else 3))
r=check([event(1100),event(600,500),event(500),event(200,100),event(100),event(0)])
x=r['groups'][0]
assert r['assessment']=='observed' and r['pages']==3 and x['peak_in_interval']==3
assert x['observed_reactivation_gaps']==2 and x['shortest_clear_to_next_ms']==300
assert x['peak_first_ms']==now and x['peak_last_ms']==now+500
assert check([event(0),event(500),event(1000)])['assessment']=='observed'
assert check([event(0),event(500),event(1001)])['assessment']=='not_observed'
assert check([event(700,0),event(500),event(0)])['groups'][0]['shortest_clear_to_next_ms'] is None
dupe=check([event(0),event(100,0),event(500),event(500)])['groups'][0]
assert dupe['ambiguous_times']==1 and dupe['distinct_activation_times']==2 and not dupe['observed_reactivation_gaps']
assert check([event(2),event(1,0),event(0)],partial=True)['assessment']=='incomplete'
assert check([event(2),event(1),event(0)],partial=True)['assessment']=='observed'
assert check([event(2,1)])['groups'][0]['peak_in_interval']==0
prefix='x'*256
for summary in [False,True]:
    result=check([event(0,label=prefix+'a'),event(1,label=prefix+'b'),event(2,label=prefix+'b',priority=1)],summary)
    assert result['group_count']==3 and all(x['message']==prefix and x['label_truncated'] for x in result['groups'])
with patch.object(a,'profile',side_effect=AssertionError):
    for repeats in [(0,3),(1001,3),(1,1),(1,11)]:
        try:a.alarm_history(seconds=1,limit=10,repeats=repeats)
        except a.ToolError:pass
        else:raise AssertionError('invalid repeat budget')
print('PASS repeat windows, distinct timestamps, unique clears, long messages, partial data and limits')