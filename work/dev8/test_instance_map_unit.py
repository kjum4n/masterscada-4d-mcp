"""Generate explicit alias suggestions without changing the runtime allowlist."""
import sys,asyncio,sqlite3
from contextlib import nullcontext
from unittest.mock import patch
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import native_design as d
import runtime_online as a

def reject(fn):
    try:fn()
    except d.p.ToolError:return
    raise AssertionError('unsafe map accepted')
def row(i,owner,field,label):
    return dict(id=i,parent=owner,name=field,owner_name=label,enabled=True,type='REAL')
owners=[20,10]
fields=['Pressure','Flow']
rows=[row(i,10+i//2*10,fields[i%2],'Насос') for i in range(4)]
for rec in rows:rec['id']+=100
out=d.map_fields(rows,owners,fields)
assert [r['parameter'] for r in out['bindings']]==[102,103,100,101]
assert not out['checked_catalog'] and out['all_selected']
fragment=out['profile_fragment']
a.instance_locations(fragment['tags'],fragment['instance_archives'])
assert fragment['instance_archives']['Field103']==[20,'Flow']
assert fragment['tags']['Field103']==[103,'REAL']
catalog={(10,'Flow'):[1,2],(20,'Pressure'):[3]}
verified=d.map_fields(rows,owners,fields,catalog)
assert [r['state'] for r in verified['bindings']]==['matched','not_found','not_found','ambiguous']
assert not verified['all_selected'] and len(verified['profile_fragment']['tags'])==1
assert verified['runtime_batches']==[dict(expected=[dict(id=102,type='REAL')])]
assert d.map_fields([dict(rows[0],enabled=False)],[10],fields[:1])['runtime_batches']==[]
assert d.map_fields([dict(rows[0],name='a.b')],[10],['a.b'])['bindings'][0]['state']=='unsupported_path'
reject(lambda:d.map_fields(rows[:-1],owners,fields))
reject(lambda:d.map_fields(rows+[rows[0]],owners,fields))
many=[row(i+1,20,'F'+str(i),'Motor') for i in range(13)]
assert [len(r['expected']) for r in d.map_fields(many,[20],[x['name'] for x in many])['runtime_batches']]==[6,6,1]
snapshot=dict(parameters=[dict(name=x) for x in fields],instance_parameters=rows)
with sqlite3.connect(':memory:') as db:
    db.executescript("""create table items(id,itemid,path);
        insert into items values(3,20,'Pressure'),(4,20,'flow');""")
    gid='a'
    def archive(path,reader):return dict(reader(db),project_guid=gid,archive_sha256='test')
    with patch.object(d,'template_archives',return_value=snapshot),patch.object(d.w,'info',return_value=dict(project_guid='a')),\
         patch.object(d.store,'editor_lock',return_value=nullcontext()),patch.object(d.w,'active',return_value={}),\
         patch.object(d.p,'archive_file',return_value='test'),patch.object(d.p,'archive_read',side_effect=archive):
        def lookup():return d.instance_map('r',99,[1,2],owners,'test')
        assert [r['state'] for r in lookup()['bindings']]==['matched','not_found','not_found','not_found']
        db.execute("insert into items values(3,70,'Other')")
        reject(lookup)
        db.execute("delete from items where itemid=70")
        assert lookup()['bindings'][0]['state']=='matched'
        gid='b'
        reject(lookup)
async def run():
    async with connect(profile='review') as (_,call):
        await call('native_instance_archive_map',expected_revision='test',template_id=1,ids=[1,2],instances=list(range(1,18)),
                   error='up to 32')
asyncio.run(run())
print('PASS owner order, aliases, closed archive match, wrong project, disabled, unsupported path and stdio')
