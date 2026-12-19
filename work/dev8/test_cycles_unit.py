"""Archived event pairing without equipment identity or current-state assumptions."""
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as api
now=int(api.datetime.now(api.timezone.utc).timestamp()*1000)-20000
def cycle(name,start,end,priority=5):
    return [[False,name,priority,now+start,now+start,True,1],
            [False,name,priority,now+end,now+start,False,2]]
def run(rows,limit=2,pages=8,minimum=0):
    replies=[]
    for i in range(0,max(1,len(rows)),limit):
        replies.append(dict(recs=rows[i:i+limit],hasMore=i+limit<len(rows),continuationPoint='opaque'+str(i)))
    with patch.object(api,'profile',return_value={}),patch.object(api,'observe',side_effect=lambda p,k,q:q({})),patch.object(api,'post',side_effect=replies):
        result=api.alarm_history(cycles=True,limit=limit,pages=pages,min_severity=minimum)
    assert 'opaque' not in str(result)
    assert result['matched']==2*result['paired_count']+sum(result['unpaired_rows'].values())
    return result
a,b=cycle('A',0,5000)
c,d=cycle('B',3000,8000,6)
result=run([d,b,c,a],1)
assert result['pages']==4 and not result['partial'] and result['paired_count']==2
assert result['paired_only']==dict(peak_concurrent=2,any_active_ms=8000,overlap_ms=2000,cumulative_ms=10000)
assert result['cycles'][0]['message']=='B'
assert run([d,b,c,a],minimum=6)['paired_only']['overlap_ms']==0
cut=run([d,b,c,a],2,1)
assert cut['partial'] and cut['possibly_more'] and not cut['cycles']
assert cut['unpaired_rows']['missing_activation']==2
assert run([a,a,b])['unpaired_rows']['ambiguous']==3
assert run([b,a,b])['unpaired_rows']['ambiguous']==3
assert run([a,d])['unpaired_rows']['missing_clear']==1
assert run([a,b]+cycle('C',5000,6000))['paired_only']['peak_concurrent']==1
assert run(cycle('C',1,1))['paired_only']['peak_concurrent']==0
assert run([a,b]+cycle('B',0,5000)+cycle('C',0,5000))['paired_only']['overlap_ms']==5000
assert run([])['paired_count']==0
assert run([a[:6]+[3]])['unpaired_rows']['other']==1
assert run([b[:4]+[None]+b[5:]])['unpaired_rows']['missing_key']==1
assert run([a,b[:4]+[now+6000]+b[5:]])['paired_count']==0
assert run(cycle(' ',1,5))['unpaired_rows']['missing_key']==2
long='Z'*256
assert not run([cycle(long+'a',0,1)[0],cycle(long+'b',0,1)[1]])['cycles']
one=run(cycle(long+'a',0,1))['cycles'][0]
assert one['label_truncated'] and one['message']==long
many=run([r for i in range(60) for r in cycle('A',i,i+1)],20)
assert many['cycles_truncated'] and len(many['cycles'])==50 and many['paired_only']['any_active_ms']==60
print('PASS cross-page alarm cycles, overlap, incomplete and duplicate events, caps, long labels and priority')
