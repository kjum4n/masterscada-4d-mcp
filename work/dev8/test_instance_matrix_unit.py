"""Resolve grouped reports by direct field name in a disposable synthetic archive."""
import asyncio,sqlite3,tempfile,shutil,hashlib,zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import client

flow=dict(field='Rate',label='Volume',op='flow',unit='m3',method='step',per='hour',max_gap_seconds=3600)
pressure=dict(field='Давление',label='Pressure',op='mean',unit='bar')
table=dict(name='Station',title='За смену',measures=[flow,pressure],rows=[
    dict(name='B',group='Насосы',instance_id=20),dict(name='A',group='Насосы',instance_id=10)])
period=dict(kind='shift',date='2025-01-01',offset_minutes=0,start='00:00',hours=2)
async def run(tmp):
    target=tmp/'outputs'
    target.mkdir()
    for f in client.entry.parent.glob('*.py'):shutil.copyfile(f,target/f.name)
    lab=tmp/'work/dev8/lab'
    (lab/'archives').mkdir(parents=True)
    (lab/'jobs').mkdir()
    (lab/'current.txt').write_text('synthetic',encoding='ascii')
    path=lab/'archives/pumps.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""create table sys_props(name,value);
          insert into sys_props values('SchemeVersion','6'),('ProjectID2','bench');
          create table items(id,itemid,name,type,path,first_time,last_time);
          create table data_raw(archive_itemid,layer,source_time,value,status_code);
          create table skipped_data_regions(archive_itemid,layer,t_start,t_end);""")
        for i,owner,field,value in [(3,10,'Rate',5),(1,20,'Давление',7),(2,20,'Rate',2),(4,10,'Давление',3)]:
            db.execute('insert into items values(?,?,?,?,?,null,null)',(i,owner,'Parameter',10,field))
            for h in range(3):
                db.execute('insert into data_raw values(?,0,?,?,0)',(i,(11644473600+1735689600+3600*h)*10000000,value))
        db.commit()
    with patch.object(client,'entry',target/client.entry.name):
        async with client.connect(profile='reports') as (_,call):
            digest=(await call('archive_items',archive='pumps'))['archive_sha256']
            async def review(**kw):
                return await call('archive_signal_review',**dict(dict(archive='pumps',archive_sha256=digest,
                      archive_ids=[3,1],audit=dict(start_ms=1735689600000,end_ms=1735696800000,min_good=3)),**kw))
            proof=await review()
            assert proof['passed'] and [r['field_path'] for r in proof['signals']]==['Rate','Давление']
            await review(archive_ids=[3,3],error='distinct archive')
            await review(archive_ids=[27],error='unknown or ambiguous')
            await review(archive_sha256='0'*64,error='archive changed')
            async def report(**kw):
                return await call('archive_instance_matrix',**dict(dict(archive='pumps',archive_sha256=digest,
                                  table=table,period=period),**kw))
            r=await report()
            assert [x['values'] for x in r['rows']]==[[4,7],[10,3]]
            assert r['total']['values']==[14,5] and r['fields']==['Rate','Давление']
            assert [x['ids'] for x in r['form']['table']['rows']]==[[2,1],[3,4]]
            common=dict(archive='pumps',form=r['form'])
            same=await call('archive_matrix',**common)
            assert same['report_id']==r['report_id'] and same['total']==r['total']
            files=(await call('archive_matrix_export',**common,report_id=r['report_id']))['files']
            for kind,meta in files.items():
                f=Path(meta['file'])
                assert f.is_relative_to(lab) and hashlib.sha256(f.read_bytes()).hexdigest()==meta['sha256']
                if kind=='xlsx':
                    with zipfile.ZipFile(f) as z:assert z.testzip() is None
                else:assert f.read_bytes().startswith(b'%PDF-')
            assert set(files)=={'xlsx','pdf'}
            await report(archive_sha256='0'*64,error='archive changed')
            await report(table=dict(table,measures=[dict(flow,field='rate')]),error='unique archive key')
            await report(table=dict(table,rows=table['rows']*2),error='duplicate instance')
            await report(table=dict(table,measures=[flow,flow]),error='duplicate field')
            with closing(sqlite3.connect(path)) as db:
                db.execute("insert into data_raw values(3,0,?,?,?)",((11644473600+1735689700)*10000000,5,0x00A80000))
                db.execute("insert into items values(9,10,'Duplicate',10,'Rate',null,null)")
                db.commit()
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            proof=await review()
            assert not proof['passed'] and proof['signals'][0]['issues']==['shutdown_marker']
            assert proof['signals'][0]['last_shutdown_ms']==1735689700000 and proof['signals'][1]['passed']
            await report(error='unique archive key')
            await call('archive_matrix_export',**common,report_id=r['report_id'],error='matrix or archive changed')
with tempfile.TemporaryDirectory() as tmp:asyncio.run(run(Path(tmp).resolve()))
print('PASS instance matrix, order, rates, grouping, exact keys, SHA, Excel and PDF through stdio')
