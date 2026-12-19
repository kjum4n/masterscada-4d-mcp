"""Offline address, pen and archive checks using synthetic data only."""
from pathlib import Path
import asyncio,sys,os,sqlite3,tempfile
from unittest.mock import patch
from client import connect
from smoke import verify_tools
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d

def reject(fn):
    try:fn()
    except (ValueError,d.p.ToolError):return
    raise AssertionError('invalid change accepted')

def batch(kind,**fields):
    return d.Batch(items=[d.Edit(id=7,kind=kind,fields=fields)])

for key,s in [('node_id','ns=2;i=123'),('node_id','ns=5;s=|var|Lab.Pump[2]'),('node_id','ns=1;g=12345678-aaab-0000-0000-000000000001'),
              ('oid','1.3.6.1.4.1.32473.9'),('endpoint','opc.tcp://station.example:4840/lab'),('ipv4','192.0.2.4'),('format','f2')]:
    assert d.literal(key,s)
for key,s in [('node_id','ns=0;i=4294967296'),('node_id','ns=1;s=Lab\n'),('node_id','ns=70000;i=3'),('node_id','ns=1;s={a}'),
        ('oid','1.40.1'),('oid','2..3'),('oid','0.0.-1'),('oid','1.3.4;update'),('endpoint','opc.tcp://user@host:10'),
        ('endpoint','opc.tcp://station:70000'),('endpoint','opc.tcp://server:4800/../x'),('endpoint','opc.tcp://300.1.2.3:9'),
        ('ipv4','224.1.1.1'),('ipv4','192.0.2.4:123'),('format','f999')]:
    assert not d.literal(key,s)
for kind,fields in [('channel',dict(oid='1.3.6')),('module',dict(retries=1)),('driver',dict(read_ms=500)),('pen',dict(source_id=4))]:
    reject(lambda:d.validate(batch(kind,**fields)))
for key,v in [('community','x'),('password','x'),('timeout_ms',0),('request_size',True)]:
    spec=batch('module',**{key:v})
    spec.allow_driver=True
    reject(lambda:d.validate(spec))
r=dict(driver='opcua',id=10,kind='channel',path=[10,1],editable=['node_id'],values=dict(node_id='ns=1;s=Test.Input'))
b=d.rewrite([r],'ns=1;','ns=2;')
assert b['items'][0]['fields']['node_id']=='ns=2;s=Test.Input' and not b['allow_driver']
reject(lambda:d.rewrite([r,dict(r,id=12)],'ns=1;','ns=2;'))
reject(lambda:d.rewrite([r],'ns=3;','ns=2;'))
reject(lambda:d.rewrite([dict(r,editable=[])],'ns=1;','ns=2;'))
rows=[dict(kind='pen',id=i,values=dict(source_id=i+10)) for i in (2,3)]
with patch.object(d,'pens',return_value=dict(items=rows)):
    swap=d.swap('r',1,2,3)['batch']
    assert [i['fields']['source_id'] for i in swap['items']]==[13,12] and not swap['allow_rebind']
    reject(lambda:d.swap('r',1,2,2))
with tempfile.TemporaryDirectory() as temp,patch.object(d.store,'lab',Path(temp).resolve()):
    path=d.store.lab/'EventsData.db'
    db=sqlite3.connect(path)
    db.executescript("""create table events_alarms(ArchiveAlarmId,ItemId);
        create table events_recs(ArchiveAlarmId,UpdateType,Time,ActiveTime,InActiveTime,Severity,Message,RecId);
        insert into events_alarms values(1,11);
        insert into events_recs values(1,1,1,1,2,5,'Bench threshold',1),(1,2,2,1,2,5,'Bench threshold',2);""")
    db.close()
    assert not d.read_events(path,11,5)['verified']
    db=sqlite3.connect(path)
    db.execute("insert into events_recs values(1,1,3,3,0,5,'Bench threshold',3)")
    db.commit()
    assert d.read_events(path,11,5)['verified']
    db.execute('update events_recs set ActiveTime=2 where RecId=2')
    db.commit()
    db.close()
    assert not d.read_events(path,11,5)['verified']

async def main():
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    async with connect() as (s,c):
        verify_tools((await s.list_tools()).tools)
        await c('native_trend_swap',expected_revision='x',trend=10,first=2,second=2,error='duplicate or invalid')
        await c('native_address_preview',expected_revision='x',ids=[],prefix='a',replacement='b',error='duplicate or invalid')
        await c('native_alarm_test',expected_revision='x',alarm=1,error='trusted test host')
        await c('native_design_plan',expected_revision='x',batch=batch('driver',read_ms=500).model_dump(),error='confirm offline')
asyncio.run(main())
print('PASS pen exchange, addresses, driver guards, event lifecycles and stdio')
