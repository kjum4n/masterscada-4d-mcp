"""Synthetic design, transaction and Runtime evidence checks. No SDK or live project."""
from pathlib import Path
from unittest.mock import patch
from contextlib import nullcontext
import sys,asyncio,os,sqlite3
from client import connect
from smoke import verify_tools
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d

def reject(fn):
    try:fn()
    except (d.p.ToolError,ValueError):return
    raise AssertionError('invalid input accepted')

def edit(kind,**fields):
    return d.Batch(items=[d.Edit(id=1,kind=kind,fields=fields)])

assert d.validate(edit('screen',fill='#ff6600'))['items'][0]['fields']=={'fill':'#FFFF6600'}
for kind,bad in [
    ('channel',dict(address='PLC')),('channel',dict(scaling=True)),('channel',dict(raw_min=4,raw_max=4,scaled_min=0,scaled_max=5)),
    ('storage',dict(autosave_ms=0)),('storage',dict(autosave=1)),('journal',dict(show_toolbar='True')),
    ('trend',dict(ticks=2.5)),('trend',dict(bad_color='red')),('graphic',dict(text='=formula')),
    ('screen',dict(width=True)),('graphic',dict(x=float('nan'))),('alarm',dict(message='{expression}')),
    ('limits',dict(high_text='A')),('archive',dict(min_ms=-1))]:
    reject(lambda:d.validate(edit(kind,**bad)))
reject(lambda:d.validate(d.Batch(items=edit('alarm',severity=2).items*2)))
req=dict(id=1,kind='archive',fields=dict(min_ms=20))
row=dict(id=1,kind='archive',locked=[],before=dict(min_ms=10,max_ms=40,percent=False,deadband=0))
row.update(after=dict(row['before'],min_ms=20))
assert len(d.audit([req],[row]))==1
for bad in [dict(locked=['min_ms']),dict(after=row['before']),dict(after=dict(row['after'],deadband=1))]:
    reject(lambda:d.audit([req],[dict(row,**bad)]))
reject(lambda:d.audit([dict(req,fields=dict(min_ms=41))],[dict(row,after=dict(row['after'],min_ms=41))]))
spec=edit('archive',min_ms=20)
token=d.m.signature([d.store.VERSION,'design','rev',{},d.validate(spec)])
with patch.object(d.store,'editor_lock',return_value=nullcontext()),patch.object(d.w,'active',return_value=dict(files={},rows=[])), \
     patch.object(d.n,'directory',return_value=None),patch.object(d.n,'scratch',return_value=nullcontext('candidate')), \
     patch.object(d.store,'invoke',side_effect=[[row],[dict(row,links=['unexpected'])]]),patch.object(d.n,'publish') as pub:
    reject(lambda:d.operate('rev',batch=spec,plan_id='wrong'))
    reject(lambda:d.operate('rev',batch=spec,plan_id=token))
    pub.assert_not_called()

def box(i,x,width):
    return dict(kind='graphic',id=i,path=[i,10,11],values=dict(x=x,y=0,width=width,height=5),
                editable=['x','y','width','height'],scope='project')
boxes=[box(1,0,20),box(2,32,10),box(3,60,20)]
assert d.arrange(boxes,'distribute_x')['batch']['items'][0]['fields']=={'x':35}
assert d.arrange(boxes,'move',4,-3)['changed']==3
assert not d.arrange(boxes,'top')['batch']
reject(lambda:d.arrange([*boxes,dict(box(4,80,10),path=[4,5,6])],'left'))
reject(lambda:d.arrange([boxes[0],dict(boxes[1],editable=[])],'left'))
reject(lambda:d.arrange([box(1,0,20),box(2,2,20),box(3,5,20)],'distribute_x'))
scale=dict(raw_min=0,raw_max=100,scaled_min=-50,scaled_max=50,scaling=True)
rows=[dict(ScanNo=i,Raw=i%100,Level=i%100-50,Fault=i%100>=50) for i in range(1,161)]
assert d.judge_trace(rows,scale)['transitions']==3
reject(lambda:d.judge_trace(rows[:60],scale))
reject(lambda:d.judge_trace([dict(rows[0],Level=5)]+rows[1:],scale))
with sqlite3.connect(':memory:') as db:
    db.executescript("""create table items(id,itemid);
        create table data_raw(archive_itemid,value,source_time,layer,status_code);
        insert into items values(1,2);
        insert into data_raw values(1,-1,0,0,0),(1,0,1,0,0),(1,1,2,0,0),(1,12,2,0,1);""")
    assert d.read_history(db,2,scale)['samples']==3
    reject(lambda:d.read_history(db,3,scale))
import tempfile
with tempfile.TemporaryDirectory() as td,patch.object(d.store,'lab',Path(td).resolve()):
    path=d.store.lab/'EventsData.db'
    assert not d.read_events(path,42,4)['verified']
    db=sqlite3.connect(path)
    db.executescript("""create table events_alarms(ArchiveAlarmId,ItemId);
        create table events_recs(ArchiveAlarmId,Active,Severity,Message,RecId,UpdateType,Time,ActiveTime,InActiveTime);
        insert into events_alarms values(1,42);
        insert into events_recs values(1,0,4,'Bench threshold',1,1,10,10,20),(1,0,4,'Bench threshold',2,2,20,10,20),
        (1,1,4,'Bench threshold',3,1,30,30,0);""")
    db.close()
    assert d.read_events(path,42,4)['verified']
    assert not d.read_events(path,42,3)['verified']
    assert not d.read_events(path,43,4)['verified']
async def main():
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    async with connect() as (s,c):
        verify_tools((await s.list_tools()).tools)
        assert (await c('native_design_schema'))['kinds']['alarm']['severity']['minimum']==1
        await c('native_design_plan',expected_revision='x',batch=edit('channel',address='invalid').model_dump(),error='unsupported design field')
        await c('native_design_read',expected_revision='x',ids=[1,1],error='duplicate or invalid')
        await c('native_design_test',expected_revision='x',ids=[1],error='trusted test host')
asyncio.run(main())
print('PASS design validation, geometry, rollback, simulated scaling, SQLite evidence and stdio')
