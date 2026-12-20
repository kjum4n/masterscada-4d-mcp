"""Group duty oracle with partial information, boundaries and inverted channels."""
import random,sys
import asyncio,sqlite3,shutil,tempfile,client
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

sys.path.insert(0,str(client.entry.parent))
import archive_duty as d
rng=random.Random(19)
for _ in range(400):
    n=rng.randint(2,16)
    required=rng.randint(1,n)
    width=rng.randint(1,35)
    rows=[[rng.choice([False,None,True]) for t in range(width)] for i in range(n)]
    def series(row):
        for i,x in enumerate(row):
            yield i*d.MS,(i+1)*d.MS,None if x is None else (0,x,0,None)
    result=d.aggregate_group([series(row) for row in rows],0,width*d.MS,required,d.p.timezone.utc)
    counts=[0]*(n+1)
    met=below=uncertain=0
    timeline=''
    for state in zip(*rows):
        low=state.count(True)
        high=n-state.count(False)
        if high==low:counts[low]+=1
        if high<required:below+=1
        elif low>=required:met+=1
        else:uncertain+=1
        timeline+='1' if high<required else ' '
    assert result['by_active_count_ms']==counts and result['count_unknown_ms']==width-sum(counts)
    assert result['met_ms']==met and result['below_ms']==below and result['uncertain_ms']==uncertain
    assert result['below_segments']==len(timeline.split())
    assert result['longest_below_ms']==max(map(len,timeline.split()),default=None)

async def run(tmp):
    target=tmp/'outputs'
    target.mkdir()
    for f in client.entry.parent.glob('*.py'):shutil.copyfile(f,target/f.name)
    folder=tmp/'work/dev8/lab/archives'
    folder.mkdir(parents=True)
    (folder.parent/'current.txt').write_text('fixture',encoding='ascii')
    (folder.parent/'jobs').mkdir()
    db=folder/'station.db'
    start=(11644473600+1735689600)*10000000
    hour=3600*10000000
    with closing(sqlite3.connect(db)) as con:
        con.executescript("""create table sys_props(name,value);
        insert into sys_props values('SchemeVersion','6'),('ProjectID2','test');
        create table data_raw(archive_itemid,layer,source_time,value,status_code);
        create table skipped_data_regions(archive_itemid,layer,t_start,t_end);
        create table items(id,itemid,name,first_time,last_time);
        insert into items values(1,10,'Running',null,null),(2,20,'Relay',null,null),(3,30,'Missing',null,null);""")
        def add(k,delta,v,status=0):
            con.execute('insert into data_raw values(?,0,?,?,?)',(k,start+delta,v,status))
        for minute,v in [(0,0),(10,1),(40,0),(60,0)]:add(1,minute*hour//60,v)
        for minute,v in [(0,0),(20,1),(50,0),(60,0)]:add(2,minute*hour//60,v)
        con.commit()
    with patch.object(client,'entry',target/client.entry.name):
        async with client.connect(profile='archives') as (_,call):
            digest=(await call('archive_items',archive='station'))['archive_sha256']
            period=dict(kind='shift',date='2025-01-01',offset_minutes=600,start='10:00',hours=1)
            channels=[dict(archive_id=i,label='Unit '+str(i),max_gap_ms=1800000) for i in (1,2,3)]
            async def show(required=1,**more):
                args=dict(archive='station',archive_sha256=digest,channels=channels[:2],period=period,required=required)
                return await call('archive_group_duty',**dict(args,**more))
            minute=60000
            r=await show()
            assert r['complete'] and r['by_active_count_ms']==[20*minute]*3
            assert r['below_segments']==2 and r['longest_below_ms']==10*minute
            inverted=await show(2,channels=[channels[0],dict(channels[1],active_high=False)])
            assert inverted['met_ms']==10*minute and inverted['below_ms']==50*minute
            for k,expected in enumerate([(40,0,20),(20,20,20),(0,40,20)],1):
                r=await show(k,channels=channels)
                assert not r['complete'] and r['count_unknown_ms']==60*minute
                assert tuple(r[f]/minute for f in ('met_ms','below_ms','uncertain_ms'))==expected
            await show(3,error='minimum')
            await show(channels=channels[:1]*2,error='unique')
            await show(channels=[dict(channels[0],short_ms=100),channels[1]],error='short_ms')
            await show(archive_sha256='0'*64,error='archive changed')
            with closing(sqlite3.connect(db)) as con:
                con.execute('insert into skipped_data_regions values(2,0,?,?)',(start+hour//2,start+hour//2))
                con.commit()
            digest=(await call('archive_items',archive='station'))['archive_sha256']
            r=await show(2)
            assert r['count_unknown_ms']==30*minute and r['uncertain_ms']==20*minute
        async with client.connect(profile='reports') as (_,call):
            from openpyxl import load_workbook
            args=dict(archive='station',archive_sha256=digest,period=period,channels=channels[:2],required=2,report_id=r['report_id'])
            await call('archive_group_export',**dict(args,required=1),error='group report changed')
            await call('archive_group_export',**dict(args,channels=channels),error='group report changed')
            assert not (folder.parent/'proofs').exists()
            saved=await call('archive_group_export',**args)
            assert not saved['complete'] and Path(saved['files']['pdf']['file']).read_bytes().startswith(b'%PDF')
            book=load_workbook(saved['files']['xlsx']['file'])
            assert book.sheetnames==['Итог','Одновременность','Интервалы','Входы']
            assert book.active['B7'].value==1200 and book.active['B8'].value==3600
            assert book.worksheets[1]['B8'].value==1800 and book.worksheets[3]['D5'].value==1800000
            assert all(c.data_type!='f' for ws in book for row in ws for c in row)
            book.close()
            day=dict(kind='day',date='2025-01-02',offset_minutes=0)
            options=dict(archive='station',archive_sha256=digest,period=day,required=1,
                         channels=[dict(channels[0],label='=1+1'),channels[1]])
            absent=await call('archive_group_duty',**options)
            assert absent['uncertain_ms']==86400000 and absent['below_segments']==0
            empty=await call('archive_group_export',**options,report_id=absent['report_id'])
            book=load_workbook(empty['files']['xlsx']['file'])
            assert book.worksheets[2]['A5'].value=='Нет наблюдаемых интервалов'
            assert book.worksheets[3]['A5'].data_type=='s'
            book.close()
with tempfile.TemporaryDirectory() as tmp:asyncio.run(run(Path(tmp).resolve()))
print('PASS 400 group timelines, thresholds with missing inputs, asynchronous edges and inverted signals via stdio')
