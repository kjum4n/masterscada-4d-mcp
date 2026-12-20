"""Paired evidence from closed archives, sub-ms skew and no many-to-one matching."""
import random,sys,hashlib
import asyncio,sqlite3,shutil,tempfile,client
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

sys.path.insert(0,str(client.entry.parent))
import native_design as d

def closest(x,ys):
    distance=min((abs(x-y) for y in ys),default=None)
    matches=[y for y in ys if abs(x-y)==distance]
    return matches[0] if len(matches)==1 else None
rng=random.Random(3)
for _ in range(500):
    a,b=(sorted(rng.sample(range(25),rng.randrange(12))) for i in range(2))
    tolerance=rng.randrange(6)
    expected=[(t,u) for t in a for u in b if abs(t-u)<=tolerance and closest(t,b)==u and closest(u,a)==t]
    assert list(d.match_ticks(a,b,tolerance))==expected

async def run(tmp):
    target=tmp/'outputs'
    target.mkdir()
    for f in client.entry.parent.glob('*.py'):shutil.copyfile(f,target/f.name)
    folder=tmp/'work/dev8/lab/archives'
    folder.mkdir(parents=True)
    (folder.parent/'current.txt').write_text('fixture',encoding='ascii')
    (folder.parent/'jobs').mkdir()
    db=folder/'station.db'
    with closing(sqlite3.connect(db)) as con:
        con.executescript("""create table sys_props(name,value);
        insert into sys_props values('SchemeVersion','6'),('ProjectID2','test');
        create table data_raw(archive_itemid,layer,source_time,value,status_code);
        create table skipped_data_regions(archive_itemid,layer,t_start,t_end);
        create table items(id,itemid,name,first_time,last_time,path);
        insert into items values(1,10,'Насос А',null,null,'Расход'),(2,20,'Насос Б',null,null,'Расход'),
           (3,10,'Вход 100%',null,null,'Давление'),(4,40,'Уровень',null,null,null),
           (5,10,'Резерв',null,null,'Давление'),(6,60,'Прямой',0,0,'');""")
        origin=d.p.ticks(d.p.datetime(1970,1,1,tzinfo=d.p.timezone.utc))
        def rows(key,*samples):
            con.executemany('insert into data_raw values(?,0,?,?,?)',
                            [(key,origin+t,v,s) for t,v,s in samples])
        rows(1,(10000,1,0),(20000,2,0),(30000,0.2,0))
        rows(2,(10000,1,0),(20000,2,0),(30001,0.3,0))
        rows(3,(10000,1,0),(20000,2,0),(30000,0.2,0),(40000,5,0),(40000,5,0),(50000,1,2),(60000,1,0xA80000))
        con.execute('insert into skipped_data_regions values(3,0,?,?)',(origin+40000,origin+60000))
        con.commit()
    with patch.object(client,'entry',target/client.entry.name):
        async with client.connect(profile='archives') as (_,call):
            sha=hashlib.sha256(db.read_bytes()).hexdigest()
            async def compare(**kw):
                args=dict(archive='station',archive_sha256=sha,reference=1,measured=2,audit=dict(start_ms=1,end_ms=6))
                return await call('archive_pair_review',**dict(args,**kw))
            exact=await compare()
            assert exact['state']=='inconclusive' and exact['unpaired_reference']==exact['unpaired_measured']==1
            assert exact['pairs']==2 and not exact['passed'] and not exact['complete']
            r=await compare(max_skew_ms=1)
            assert r['state']=='different' and r['complete'] and not r['passed']
            assert r['pairs']==3 and r['outside']==1 and r['exact_time_pairs']==2
            assert r['worst']['delta']==0.1 and r['worst']['offset_ms']==0.0001
            assert r['first_deviations']==[r['worst']]
            assert (await compare(max_skew_ms=1,absolute_tolerance=0.1))['passed']
            dirty=await compare(measured=3)
            assert dirty['state']=='inconclusive' and dirty['issues']==['archive_quality']
            assert dirty['pairs']==3 and dirty['signals'][1]['skipped'] and dirty['signals'][1]['duplicates']==1
            assert dirty['signals'][1]['shutdown_markers']==dirty['signals'][1]['invalid']==1
            empty=await compare(measured=4)
            assert not empty['pairs'] and empty['worst'] is None and empty['mean_absolute_error'] is None
            await compare(measured=1,error='distinct')
            await compare(measured=7,error='unknown')
            await compare(absolute_tolerance=-1,error='tolerance')
            await compare(max_skew_ms=60001,error='skew')
            await compare(archive_sha256='0'*64,error='archive changed')
            assert hashlib.sha256(db.read_bytes()).hexdigest()==sha
with tempfile.TemporaryDirectory() as tmp:asyncio.run(run(Path(tmp).resolve()))
print('PASS 500 nearest-pair comparisons and closed archive tolerance, exclusions, sub-ms timing and hash via stdio')
