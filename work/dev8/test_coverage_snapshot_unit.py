"""A provider and a report input keep their independent archive status."""
import sys,sqlite3,asyncio
from contextlib import closing
from unittest.mock import patch
from client import entry,connect
sys.path.insert(0,str(entry.parent))
import native_design as d
from native_inspect import archive_coverage_rows
digest='b'*64
query=dict(archive='bench',archive_sha256=digest,audit=dict(start_ms=100,end_ms=200,min_good=1))
settings={10:dict(id=10,name='Level',parent=1,enabled=True,type='REAL',template=1),
          11:dict(id=11,name='Flow',parent=2,enabled=False,type='REAL',template=1)}
provider=dict(id=12,name='Original',parent=3,enabled=True,type='REAL',template=1)
owners={10:('MasterSCADA.ObjectInstance',1),11:('MasterSCADA.Object',2),12:('MasterSCADA.Object',3)}
with closing(sqlite3.connect(':memory:')) as db:
    db.executescript("""create table items(id,itemid,path);
    insert into items values(1,1,'Level'),(2,12,null),(3,10,'');
    create table data_raw(archive_itemid,source_time,layer,value,status_code);
    insert into data_raw values(2,116444736001500000,0,16,0),(3,116444736001500000,0,16,0);
    create table skipped_data_regions(archive_itemid,layer,t_start,t_end);""")
    def read(path,fn):return dict(fn(db),archive_sha256=digest,project_guid='bench')
    def check(ids=(10,),guid='bench',**opts):
        out=archive_coverage_rows([dict(signal=i) for i in ids],settings)
        out['origins']=dict(providers=[provider])
        with patch.object(d.p,'archive_read',side_effect=read),patch.object(d.p,'archive_file',return_value='fixture'):
            return d.check_snapshot(out,owners,guid,d.CoverageSnapshot(**dict(query,**opts)))
    def reject(**opts):
        try:check(**opts)
        except d.p.ToolError:return
        raise AssertionError('expected rejection')
    out=check([10,11,None,15])
    assert [x['observed'] for x in out['consumers']]==['failed','disabled','unbound','unsupported']
    assert out['snapshot']['signals'][-1]['passed'] and not out['snapshot']['passed']
    assert not check()['snapshot']['passed']
    db.execute('insert into data_raw values(1,116444736001500000,0,1,0)')
    assert check()['snapshot']['passed']
    assert not check([10,11])['snapshot']['passed']
    reject(guid='other')
    reject(archive_sha256='c'*64)
    reject(audit=dict(start_ms=300,end_ms=200))
    db.execute("insert into items values(4,1,'Level')")
    assert check()['consumers'][0]['observed']=='ambiguous'
    owners[10]=('MasterSCADA.Object',8)
    assert check()['consumers'][0]['observed']=='unknown_owner'
async def run():
    async with connect(profile='review') as (session,call):
        info=next(t for t in (await session.list_tools()).tools if t.name=='native_archive_coverage')
        assert 'snapshot' in info.input_schema['properties']
        await call('native_archive_coverage',expected_revision='none',snapshot=query,error='select screens or reports')
asyncio.run(run())
print('PASS direct and instance archive keys, missing consumer data, no fallback, schema, project and hash guards')
