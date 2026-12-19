from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
now=int(a.datetime.now(a.timezone.utc).timestamp()*1000)-500
rows=[[False,'Alert',5,now-5000,now-5000,False,1],
      [False,'Alert',5,now,now-5000,True,2],[None,'Message',2,now-100,None,None,9]]
def read(method,**kw):
    assert method=='GetArchivedEvents' and kw['inverse'] and kw['filter']==''
    return dict(hasMore=False,continuationPoint='not-for-client',recs=rows)
with patch.object(a,'profile',return_value={}),patch.object(a,'observe',side_effect=lambda p,k,q:q({})),patch.object(a,'post',read):
    events=a.alarm_history()
    assert not events['possibly_more'] and 'not-for-client' not in str(events)
    assert [x['event'] for x in events['records']]==['cleared','other','activated']
    assert events['records'][0]['duration_ms']==5000 and events['records'][1]['duration_ms'] is None
    assert not events['records'][2]['archived_active']
    assert len(a.alarm_history(min_severity=5)['records'])==2
    assert a.alarm_history(limit=1)['possibly_more']
    rows[0][3]=now-7200000
    try:a.alarm_history()
    except a.Fault:pass
    else:raise AssertionError('out-of-window event')
print('PASS archived state versus event, duration, filtering and time bounds')
