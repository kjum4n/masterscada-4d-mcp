from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as api
now=int(api.datetime.now(api.timezone.utc).timestamp()*1000)-500
def page(records,more,key):
    return dict(recs=records,hasMore=more,continuationPoint=key)

high=[False,'Pump',7,now,now-5000,True,2]
low=[False,'Pump',4,now,now,False,1]
start=[False,'Pump',7,now-5000,now-5000,False,1]
def run(replies,**args):
    calls=[]
    def read(method,**kw):
        assert method=='GetArchivedEvents' and kw['inverse'] and kw['filter']==''
        if calls:
            assert kw['continuationPoint']==replies[len(calls)-1]['continuationPoint']
            assert kw['startTime']==calls[0]['startTime'] and kw['endTime']==calls[0]['endTime']
        else:assert 'continuationPoint' not in kw
        calls.append(kw)
        return replies[len(calls)-1]
    with patch.object(api,'profile',return_value={}),patch.object(api,'observe',side_effect=lambda p,k,q:q({})),patch.object(api,'post',read):
        return api.alarm_history(summary=True,**args)
replies=[page([high,low],True,'privateKey'),page([start,start],False,'endKey')]
result=run(replies,pages=4,limit=2)
assert 'privateKey' not in str(result) and 'endKey' not in str(result)
assert not result['possibly_more'] and result['matched']==4 and result['pages']==2
assert result['group_count']==2 and not result['groups_truncated']
first=result['groups'][0]
assert (first['activated'],first['cleared'],first['longest_ms'],first['timed_clears'])==(2,1,5000,1)
filtered=run(replies,pages=2,limit=2,min_severity=7)
assert filtered['examined']==4 and filtered['matched']==3 and filtered['group_count']==1
partial=run(replies,pages=1,limit=2)
assert partial['possibly_more'] and partial['examined']==2
for bad in [page([low],True,'privateKey'),page([],True,'next'),page([high],True,None)]:
    try:run([replies[0],bad],pages=4,limit=2)
    except api.Fault:pass
    else:raise AssertionError('missing or invalid page cursor')
groups=run([page([[False,str(i),1,now,now,False,1] for i in range(55)],False,'x')])
assert groups['groups_truncated'] and groups['group_count']==55 and len(groups['groups'])==50
try:run([],pages=8,limit=101)
except api.ToolError:pass
else:raise AssertionError('event budget')
print('PASS fixed window, private continuation, matching, grouping, duplicate events, caps and bad cursors')
