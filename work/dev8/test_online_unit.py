"""Synthetic only. All enabled API calls use a fake transport."""
import asyncio,json,os,sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as api
from client import connect
p=dict(url=api.URL,project_id=api.store.DEMO_GUID,version='1',tags={'Level':[1,'REAL']})
def config(**overrides):
    os.environ['MS4D_DIAGNOSTIC_PROFILE']=json.dumps({**p,**overrides})

async def disabled():
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    async with connect() as (_,call):
        await call('runtime_status',error='diagnostics disabled')
        await call('runtime_read',tags=['Level'],error='diagnostics disabled')

def test():
    os.environ['MS4D_TRUSTED_TEST_HOST']='1'
    with patch.object(api,'post',side_effect=AssertionError):
        for bad in [dict(url='http://localhost:8045'),dict(version='*'),dict(tags={'x':[True,'BOOL']}),
                    dict(project_id='other'),dict(extra='*'),dict(tags={'a':[1,'INT'],'b':[1,'REAL']})]:
            config(**bad)
            try:api.status()
            except api.ToolError:pass
            else:raise AssertionError('invalid profile accepted')
        config()
        for names in [[],['Level','Level'],['other']]:
            try:api.read(names)
            except api.ToolError:pass
            else:raise AssertionError('invalid selection')
    assert api.decode('PublishData',b'{"sequenceNumber":0,"sequenceNumber":5}')=={'sequenceNumber':5}
    assert api.decode('Logout',b'{"code":0,"code":0}')=={'code':0}
    for method,raw in [('Logout','{"code":0,"code":1}'),('GetState','{"projectId":1,"projectId":2}'),
                       ('PublishData','{"recs":[{"value":3,"value":2}]}')]:
        try:api.decode(method,raw)
        except api.Fault:pass
        else:raise AssertionError('unexpected duplicate allowed')
    calls=[]
    now=1700000005000
    def fake(method,**args):
        calls.append(method)
        if method=='GetState':return dict(projectId=p['project_id'],projectVersion=1,projectSessionId=1)
        if method=='Login':return dict(sessionId=1)
        if method=='CreateDataSubscription':return dict(subscriptionId=1)
        if method=='CreateMonitoredDataItems':return dict(items=[dict(clientHandle=1,statusCode=0)])
        if method=='PublishData':
            return dict(serverTime=now,recs=[dict(clientHandle=1,sourceTime=now-age,value=i,statusCode=q)
                      for i,(age,q) in enumerate([(3000,0),(1000,2147483648),(0,None)])])
        assert method in ['DeleteDataSubscription','Logout']
        return {}
    with patch.object(api,'post',fake):
        data=api.read(['Level'],3)
        pts=data['tags']['Level']['samples']
        assert [r['quality'] for r in pts]==['good','nonzero','unknown']
        assert [r['freshness'] for r in pts]==['stale','fresh','fresh']
        assert [r['value'] for r in pts]==[0,1,2]
        assert calls[-2:]==['DeleteDataSubscription','Logout']
        with patch.object(api,'state',side_effect=[1,2]):
            assert api.read(['Level'])==dict(connection='runtime_restarted')
    def archive(method,**args):
        if method=='GetArchiveItems':return dict(serverTime=now,items=[dict(archiveItemId=4,statusCode=0,type='REAL')])
        if method=='HistoryReadRaw':
            assert args['parameters']['startTime']==now-30000 and args['data'][0]['archiveItemId']==4
            return dict(data=[dict(archiveItemId=4,values=[[now-90,4,0],[now-70,8,0],[now-50,12,32]])])
        return fake(method,**args)
    with patch.object(api,'post',archive):
        hist=api.history('Level',limit=2)
        assert hist['truncated'] and [row['value'] for row in hist['samples']]==[8,12]
        assert hist['samples'][-1]['quality_code']==32
    def events(method,**args):
        if method=='CreateEventSubscription':return dict(subscriptionId=4)
        if method=='CreateMonitoredEvents':return dict(items=[dict(statusCode=0)])
        if method in ('RefreshEvents','DeleteEventSubscription'):return {}
        if method=='PublishEvents':
            return dict(serverTime=now,recs=[dict(clientHandle=1,fields=[a,'test',4,now,0 if a else 4,'type',1,23,now,None,'',None,'Test.Parent'])
                         for a in [True,False]])
        return fake(method,**args)
    with patch.object(api,'post',events),patch.object(api,'sleep',return_value=None):
        assert api.alarms()['active']==[]
    with patch.object(api,'post',return_value={'projectId':'other'}) as rpc:
        assert api.read(['Level'])==dict(connection='project_mismatch') and rpc.call_count==1
    with patch.object(api,'post',side_effect=api.Fault('disconnected')):
        assert api.read(['Level'])==dict(connection='disconnected')
    with patch.object(api,'HTTPConnection',side_effect=AssertionError):
        try:api.post('WriteData')
        except api.Fault:pass
        else:raise AssertionError('invalid method')
    print('PASS local profile, stdio disabled, source time, quality, outage, restart and session cleanup')

if __name__=='__main__':
    asyncio.run(disabled())
    test()
