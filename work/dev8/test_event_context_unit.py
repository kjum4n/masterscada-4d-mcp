from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as api

stamp=1700000010000
base=stamp-2000
profile={'tags':{'Flow':[1,'REAL'],'Ready':[2,'BOOL'],'Absent':[3,'INT']}}
def fake(method,**kw):
    if method=='GetArchiveItems':
        x=kw['items'][0]
        if x['itemId']==3:return dict(serverTime=stamp,items=[])
        return dict(serverTime=stamp,items=[dict(statusCode=0,type=x['type'],archiveItemId=x['itemId'],
                startTime=stamp-20000,endTime=stamp)])
    if method=='GetArchivedEvents':
        assert kw['endTime']==stamp+1 and kw['startTime']==stamp-10000
        return dict(recs=[[True,'A',5,base,base,False,1],[False,'B',2,base-2000,None,None,3]])
    assert method=='HistoryReadRaw'
    assert kw['parameters']['startTime']==base-1000 and kw['parameters']['endTime']==base+1001
    key=kw['data'][0]['archiveItemId']
    rows=([[base-1000,0,0],[base,1,0],[base,2,0],[base+500,4,32],[base+800,6,0]]
          if key==1 else [[base,False,0],[base+1,None,None]])
    return dict(data=[dict(archiveItemId=key,values=rows)])
with patch.object(api,'profile',return_value=profile),patch.object(api,'observe',side_effect=lambda p,k,q:q({})),patch.object(api,'post',side_effect=fake):
    result=api.event_context(list(profile['tags']),10,1000,0,1)
    assert result['events_truncated'] and result['matched']==2 and not result['possibly_more']
    item=result['records'][0]
    assert item['event_ms']==base and not item['window_clipped']
    signals=item['signals']
    assert not any(signals['Absent'].values())
    flow=signals['Flow']
    assert flow['before']['usable'] and flow['before']['value']==0 and flow['before']['offset_ms']==-1000
    assert not flow['after']['usable'] and flow['after']['quality_code']==32
    assert flow['exact']==dict(usable=False,duplicates=2,offset_ms=0)
    ready=signals['Ready']
    assert ready['before'] is None and ready['exact']['usable'] and ready['exact']['value'] is False
    assert ready['after']['quality']=='unknown' and not ready['after']['usable']
    assert not api.event_context(['Ready'],10,1000,10,1)['records']
    for tags in [[],['Flow','Flow'],['External']]:
        try:api.event_context(tags,10,1000,2,1)
        except api.ToolError:pass
        else:raise AssertionError('expected tag validation')
print('PASS exact window, duplicate timestamps, nearest bad sample, missing tags, boolean false and severity')
