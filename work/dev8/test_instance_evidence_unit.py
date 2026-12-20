"""Audit raw layer data of a closed archive on a fixed time axis."""
import sys,asyncio,sqlite3
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import native_design as d

with sqlite3.connect(':memory:') as db:
    db.executescript("""create table data_raw(archive_itemid,layer,source_time,status_code,value);
    create table skipped_data_regions(archive_itemid,layer,t_start,t_end);""")
    def ticks(ms):return 116444736000000000+ms*10000
    def write(ms,code=0,value=12,layer=0):
        db.execute('insert into data_raw values(3,?,?,?,?)',(layer,ticks(ms),code,value))
    def proof(limit=50,**opts):
        return d.field_evidence(db,3,d.InstanceWindow(start_ms=10,end_ms=50,**opts),[limit])
    write(9)
    write(51)
    write(11,layer=1)
    assert proof()['issues']==['insufficient_good']
    write(20)
    assert proof(max_gap_ms=29)['issues']==['gap_over_limit']
    write(50)
    assert proof(min_good=2,max_gap_ms=30)['passed']
    assert proof()['gaps_ms']==dict(leading=10,internal=30,trailing=0)
    write(10,value=-99)
    write(10,value=80)
    write(30,None)
    write(31,1)
    write(32,0,None)
    db.execute('insert into skipped_data_regions values(3,0,?,?)',(ticks(1),ticks(10)))
    a=proof(min_good=4,max_gap_ms=29)
    assert a['minimum']==a['maximum']==dict(value=12,source_ms=20)
    assert a['records']==7 and a['unique_good']==2 and a['duplicates']==1 and a['invalid']==3
    assert a['issues']==['insufficient_good','invalid_samples','duplicate_timestamps','skipped_regions','gap_over_limit']
    assert a['first_ms']==20 and a['last_ms']==50
    write(35,0x00A80000)
    a=proof()
    assert a['shutdown_markers']==1 and a['last_shutdown_ms']==35
    assert a['invalid']==3 and a['unique_good']==2 and 'shutdown_marker' in a['issues']
    try:proof(6)
    except d.p.ToolError:pass
    else:raise AssertionError('row limit')
async def run():
    async with connect(profile='review') as (_,call):
        for archive,end in [(None,500),('test',5),('test',2678400010)]:
            await call('native_instance_archive_map',expected_revision='test',template_id=1,ids=[2],instances=[3],
                       archive=archive,audit=dict(start_ms=10,end_ms=end),error='audit needs')
asyncio.run(run())
print('PASS archive evidence, UTC bounds, rejected values, duplicates, skipped regions, gap policy and stdio')
