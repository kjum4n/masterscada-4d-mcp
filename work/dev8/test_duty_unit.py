"""Binary signal totals via a synthetic local stdio installation."""
import asyncio,sqlite3,shutil,tempfile,client
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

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
        # Both shift boundaries have edges. Only the left boundary is included.
        for minute,v in [(-1,0),(0,1),(5,1),(15,0),(22,1),(30,0),(40,0),(60,1)]:
            add(1,minute*hour//60,v)
        for minute,v in [(0,0),(5,1),(8,1),(8,0),(9,0),(10,1),(14,2),(18,0),(19,1),(22,0),(23,1),(59,0)]:
            add(2,minute*hour//60,v)
        add(2,2*hour//60,0,0x00A80000)
        add(2,13*hour//60,0,32)
        con.execute('insert into skipped_data_regions values(2,0,?,?)',(start+20*hour//60,start+21*hour//60))
        con.execute("insert into items values(4,40,'Flow',null,null)")
        for minute in range(0,61,10):add(4,minute*hour//60,minute)
        con.commit()
    with patch.object(client,'entry',target/client.entry.name):
        async with client.connect(profile='review') as (_,call):
            digest=(await call('archive_items',archive='station'))['archive_sha256']
            period=dict(kind='shift',date='2025-01-01',offset_minutes=600,start='10:00',hours=1)
            channels=[dict(archive_id=i,label='Привод '+str(i),max_gap_ms=1200000,short_ms=900000) for i in (1,2,3)]
            async def show(**opts):
                return await call('archive_duty_report',**dict(dict(archive='station',archive_sha256=digest,
                                  period=period,channels=channels),**opts))
            data=await show()
            a,b,c=data['channels']
            assert data['duration_ms']==3600000 and not data['complete'] and a['complete']
            assert a['active_ms']==23*60000 and a['inactive_ms']==37*60000 and a['unknown_ms']==0
            assert a['starts']==a['stops']==a['completed']==2 and a['short_cycles']==1
            assert a['short_examples'][0]['duration_ms']==480000 and a['longest_ms']==900000
            assert a['short_examples'][0]['start'].endswith('10:22:00.000000+10:00')
            assert b['active_ms']==0 and b['inactive_ms']==3*60000 and b['unknown_ms']==57*60000,b
            assert b['starts']==3 and b['completed']==b['stops']==0
            assert b['context']==dict(read=14,inside=14,duplicate_records=2,non_binary=1,shutdowns=1,bad_quality=1,skipped_regions=1)
            assert c['active_ms'] is c['inactive_ms'] is None and c['unknown_ms']==3600000
            async def split(**kw):
                test=dict(label='Насос',unit='м³',rate_id=4,state_id=1,max_rate_gap_ms=600000,max_state_gap_ms=1200000,
                          method='linear',per='minute')
                return await call('archive_flow_split',archive='station',archive_sha256=digest,period=period,pairs=[dict(test,**kw)])
            flow=(await split())['pairs'][0]
            # Integral of t over [0,15) and [22,30) is 320.5
            assert flow['complete'] and flow['observed_amount']==1800
            assert flow['by_state']['active']['amount']==320.5 and flow['by_state']['inactive']['amount']==1479.5
            assert flow['by_state']['unknown']['amount'] is None and flow['joint_ms']==3600000
            step=(await split(method='step',per='hour'))['pairs'][0]
            assert step['observed_amount']==25 and step['by_state']['active']['amount']==3.5
            missing=(await split(max_state_gap_ms=1))['pairs'][0]
            assert not missing['complete'] and missing['by_state']['unknown']['amount']==1800 and missing['joint_ms']==0
            gap=(await split(max_rate_gap_ms=1))['pairs'][0]
            assert gap['observed_amount'] is None and gap['state_unknown_ms']==0 and gap['joint_ms']==0
            assert gap['by_state']['active']['rate_unknown_ms']==1380000 and gap['rate_unknown_ms']==3600000
            reverse=(await split(active_high=False))['pairs'][0]
            assert reverse['by_state']['active']['amount']==1479.5
            inv=(await show(channels=[dict(channels[0],active_high=False)]))['channels'][0]
            assert inv['active_ms']==a['inactive_ms'] and inv['completed']==1
            for kind,hours in [('day',24),('month',744)]:
                wide=await show(period=dict(kind=kind,date='2025-01-01',offset_minutes=0))
                assert wide['duration_ms']==hours*3600000 and wide['channels'][0]['starts']==3
            await show(channels=[channels[0]]*2,error='unique channel')
            await show(channels=[dict(channels[0],archive_id=99)],error='unknown or ambiguous')
            await show(archive_sha256='bad',error='archive changed')
            await show(channels=[dict(channels[0],max_gap_ms=0)],error='max_gap_ms')

        async with client.connect(profile='reports') as (_,call):
            from openpyxl import load_workbook
            pair=dict(label='Насос 1',unit='м³',rate_id=4,state_id=1,max_rate_gap_ms=600000,max_state_gap_ms=1200000,
                      method='linear',per='minute')
            config=dict(archive='station',archive_sha256=digest,period=period,
                        pairs=[pair,dict(pair,label='Резервный насос',state_id=2),dict(pair,label='Контур 3',state_id=3)])
            view=await call('archive_flow_split',**config)
            assert view['shared_rate_ids']==[4]
            assert not view['complete'] and view['pairs'][0]['by_state']['active']['amount']==320.5
            saved_flow=await call('archive_flow_export',**config,report_id=view['report_id'])
            assert not saved_flow['complete'] and Path(saved_flow['files']['pdf']['file']).read_bytes().startswith(b'%PDF')
            workbook=load_workbook(saved_flow['files']['xlsx']['file'])
            assert workbook.sheetnames==['Расход','Покрытие','Параметры']
            assert 'двойному учёту' in workbook.active['A9'].value
            assert workbook.active['C5'].value==320.5 and workbook.active['D5'].value==1479.5
            assert workbook.active['E7'].value==1800 and workbook.active['F5'].value==1800
            assert workbook.worksheets[1]['B5'].value==3600 and workbook.worksheets[1]['D7'].value==3600
            assert workbook.worksheets[2]['B5'].value=='4' and workbook.worksheets[2]['E5'].value=='Линейный'
            assert all(c.data_type!='f' for ws in workbook for row in ws for c in row)
            workbook.close()
            await call('archive_flow_export',**dict(config,pairs=[dict(pair,method='step')]),report_id=view['report_id'],error='flow report changed')
            args=dict(archive='station',archive_sha256=digest,period=period,channels=channels)
            saved=await call('archive_duty_export',**args,report_id=data['report_id'])
            assert not saved['complete'] and Path(saved['files']['pdf']['file']).read_bytes().startswith(b'%PDF')
            book=load_workbook(saved['files']['xlsx']['file'])
            assert book.sheetnames==['Состояния','Условия','Циклы 1']
            assert book.active['B5'].value==1380 and book.active['D7'].value==3600 and book.active['B7'].value=='—'
            assert book.active['H5'].value==1 and book.worksheets[2]['D5'].value==480000
            assert book.worksheets[1]['D5'].value==900000
            assert all(cell.data_type!='f' for sheet in book for cells in sheet for cell in cells)
            book.close()
            args['channels']=[dict(channels[0],short_ms=None,label='=1+2')]
            await call('archive_duty_export',**args,report_id=data['report_id'],error='duty report changed')
            plain=await call('archive_duty_report',**args)
            only=await call('archive_duty_export',**args,report_id=plain['report_id'],format='xlsx')
            assert only['complete'] and set(only['files'])=={'xlsx'}
            book=load_workbook(only['files']['xlsx']['file'])
            assert len(book.sheetnames)==2 and book.active['A5'].data_type=='s'
            book.close()

with tempfile.TemporaryDirectory() as tmp:asyncio.run(run(Path(tmp).resolve()))
print('PASS duty, boundary edges, polarity, bad values, gaps, completed cycles and missing time via stdio')
