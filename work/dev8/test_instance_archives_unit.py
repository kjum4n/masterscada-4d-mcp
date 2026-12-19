"""Explicit archive addresses for direct fields on two local instances."""
import sys,os,json,sqlite3,asyncio
from unittest.mock import patch
from client import entry,connect
sys.path.insert(0,str(entry.parent))
import runtime_online as a
import periods

tags={'SpeedA':[11,'INT'],'FlowA':[12,'REAL'],'SpeedB':[21,'INT'],'Direct':[31,'REAL']}
paths={'SpeedA':[1,'Скорость'],'SpeedB':[2,'Скорость'],'FlowA':[1,'FlowRate']}
def config(locations):
    return json.dumps(dict(url=a.URL,project_id=a.store.DEMO_GUID,version='3',tags=tags,instance_archives=locations))
with patch.dict(os.environ,dict(MS4D_TRUSTED_TEST_HOST='1')):
    for invalid in [None,[],{'X':[1,'Flow']},{'SpeedB':[True,'Rate']},{'SpeedB':[0,'Rate']},
                    {'FlowA':[1,'F.X']},{'FlowA':[1,'Rate[2]']},{'FlowA':[1,'']},{'FlowA':[1,'X','Y']},
                    {'FlowA':[1,'../path']},{'FlowA':[1,'='+'X']},{'FlowA':[1,'X'*65]},
                    {'SpeedA':[1,'Rate'],'SpeedB':[1,'RATE']}]:
        os.environ['MS4D_DIAGNOSTIC_PROFILE']=config(invalid)
        try:a.profile()
        except a.ToolError:pass
        else:raise AssertionError('bad instance selector')
    os.environ['MS4D_DIAGNOSTIC_PROFILE']=config(paths)
    profile=a.profile()
assert profile['tags']==tags
assert a.archive_address(profile,'SpeedA')==dict(taskId=0,itemId=1,path='Скорость',type='INT')
assert a.archive_address(profile,'Direct')==dict(taskId=0,itemId=31,path='',type='REAL')
def reply(method,**args):
    if method=='GetArchiveItems':
        q=args['items'][0]
        code={(1,'Скорость'):5,(1,'FlowRate'):6,(2,'Скорость'):7,(31,''):8}[(q['itemId'],q['path'])]
        return dict(items=[dict(statusCode=0,archiveItemId=code,type=q['type'],startTime=2000,endTime=3000)],serverTime=4000)
    assert method=='HistoryReadRaw'
    number=args['data'][0]['archiveItemId']
    return dict(data=[dict(archiveItemId=number,values=[[2100,number,0],[2800,number+1,0]])])
with patch.object(a,'profile',return_value=profile),patch.object(a,'observe',side_effect=lambda p,k,q:q({})),patch.object(a,'post',side_effect=reply):
    inputs=[a.ArchiveInput(id=i,type=t) for i,t in tags.values()]
    data=a.archive_check(inputs,3,2,None)
    assert data['passed'] and [x['id'] for x in data['checks']]==[11,12,21,31]
    catalog=a.archive_catalog(list(tags))['tags']
    assert catalog['SpeedB']['instance_id']==2 and catalog['FlowA']['field_path']=='FlowRate'
    assert 'instance_id' not in catalog['Direct']
    assert [a.history(k,3)['samples'][0]['value'] for k in tags]==[5,6,7,8]
    assert [a.archive_totals([k],3,1000,[])['tags'][k]['time_mean'] for k in tags]==[5.5,6.5,7.5,8.5]
with sqlite3.connect(':memory:') as db:
    db.executescript("""create table items(id,itemid,name,first_time,last_time,path);
      insert into items values(3,7,'A',null,null,'Flow'),(4,7,'B',null,null,'Power');""")
    with patch.object(periods,'archive_file',return_value=None),patch.object(periods,'archive_read',side_effect=lambda p,f:f(db)):
        assert [(i['parameter'],i['field_path']) for i in periods.items('demo',0,10)['items']]==[(7,'Flow'),(7,'Power')]
async def test():
    with patch.dict(os.environ,dict(MS4D_TRUSTED_TEST_HOST='1',MS4D_DIAGNOSTIC_PROFILE=config({'Bad':[2,'Flow']}))):
        async with connect(profile='runtime') as (_,call):
            await call('runtime_history',tag='FlowA',error='unapproved instance alias')
asyncio.run(test())
print('PASS instance archive selection, separate live IDs, same field on different owners, SQLite paths, stdio refusals')
