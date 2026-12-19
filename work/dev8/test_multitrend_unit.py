"""Synchronized archive groups on a deterministic in-process transport."""
from unittest.mock import patch
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as rt
now=1700000000000
profile={'tags':{'A':[1,'REAL'],'B':[2,'BOOL'],'C':[3,'DINT'],'D':[4,'DINT'],'E':[5,'REAL']}}
def observe(p,kind,query):
    return query({})
def fake(method,**args):
    if method=='GetArchiveItems':
        item=args['items'][0]
        cfg=dict(statusCode=0,type=item['type'],archiveItemId=item['itemId'],startTime=now-20000,endTime=now-2)
        if item['itemId']==3:cfg=dict(statusCode=1)
        if item['itemId']==4:cfg['type']='REAL'
        if item['itemId']==5:cfg.update(startTime=0,endTime=0)
        return dict(serverTime=now+item['itemId']-1,items=[cfg])
    assert method=='HistoryReadRaw'
    assert args['parameters']['endTime']==now+1
    idx=args['data'][0]['archiveItemId']
    rows=([[now-9000,1.1,0],[now-8000,3.1,0],[now-7000,55,32],[now-2000,0,0]]
        if idx==1 else [[now-9000,False,0],[now-1,True,0]])
    return dict(data=[dict(archiveItemId=idx,values=rows)])
with patch.object(rt,'profile',return_value=profile),patch.object(rt,'observe',side_effect=observe),patch.object(rt,'post',side_effect=fake):
    tags=list(profile['tags'])
    group=rt.trend_set(tags,10,4)
    assert len(group['axis'])==4 and group['axis'][-1]['to_ms']==now
    assert group['tags']['C']['state']=='unavailable' and group['tags']['D']['state']=='type_mismatch'
    assert group['tags']['E']['state']=='no_time_bounds'
    x=group['tags']['A']['buckets']
    assert x[0]['minimum']==1.1 and x[0]['maximum']==3.1
    assert x[1]['good']==0 and x[1]['samples']==1 and x[1]['last'] is None
    assert x[2]['samples']==0 and x[-1]['last']==0
    y=group['tags']['B']['buckets']
    assert y[0]['last'] is False and y[-1]['last'] is True
    assert 'archiveItemId' not in str(rt.archive_catalog(tags))
print('PASS simultaneous archive windows, bad quality, gaps, type mismatch, numeric zero and boolean false')

with patch.object(rt,'_post',side_effect=[{},rt.Fault('disconnected'),{}]):
    rt.post('GetState')
    try:rt.post('GetState')
    except rt.Fault:pass
    rt.post('GetState')
stats=rt.metrics()
assert stats['transport']['outages']==stats['transport']['recoveries']==1
assert stats['methods']['GetState']['calls']==3 and stats['methods']['GetState']['errors']==1
print('PASS process-local request counters and transport recovery')
