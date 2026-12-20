"""Closed event records, full-precision keys and incomplete or ambiguous occurrences."""
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
import client
import tempfile,sqlite3,asyncio,shutil
origin=116444736000000000

def populate(file):
    with closing(sqlite3.connect(file)) as db:
        db.executescript("""create table events_sys_props(name,value);
        insert into events_sys_props values('EventsSchemeVersion','14'),('ProjectID2','fixture');
        create table events_alarms(ArchiveAlarmId,ItemId);
        insert into events_alarms values(1,101),(2,102);
        create table skipped_events_intervals(t_begin,t_end);
        create table events_recs(RecId,ArchiveAlarmId,Time,ActiveTime,InActiveTime,UpdateType,Severity,Message,Acked,
                                 UserName default 'PRIVATE_LABEL',Comment default 'PRIVATE_LABEL',UserAddress default 'PRIVATE_LABEL');
        """)
        def add(i,alarm,start,stop,op=1):
            db.execute('insert into events_recs(RecId,ArchiveAlarmId,Time,ActiveTime,InActiveTime,UpdateType,Severity,Message,Acked) values(?,?,?,?,?,?,?,?,?)',
                       (i,alarm,origin+(stop if op==2 else start),origin+start,origin+stop,op,6,'Давление %',0))
        add(1,1,10000,40000)
        add(2,2,12000,30000)
        add(3,1,10001,20000)
        add(4,1,10001,20000,2)
        add(5,2,12000,30000,2)
        add(6,1,10000,40000,2)
        add(7,2,45000,47000)
        add(8,2,45000,47000)
        add(9,3,49000,50000)
        db.execute('insert into skipped_events_intervals values(?,?)',(origin+50000,origin+60000))
        db.commit()

async def test(root):
    dest=root/'outputs'
    dest.mkdir()
    for f in client.entry.parent.glob('*.py'):shutil.copyfile(f,dest/f.name)
    folder=root/'work/dev8/lab/archives'
    folder.mkdir(parents=True)
    (folder.parent/'current.txt').write_text('fixture',encoding='ascii')
    (folder.parent/'jobs').mkdir()
    path=folder/'events.db'
    populate(path)
    with patch.object(client,'entry',dest/client.entry.name):
        async with client.connect(profile='reports') as (_,call):
            async def journal(**kw):return await call('archive_event_journal',archive='events',**kw)
            page=await journal(limit=3)
            assert 'PRIVATE_LABEL' not in str(page) and page['skipped_intervals']
            pin=page['archive_sha256']
            async def repeats(**kw):
                opts=dict(archive='events',archive_sha256=pin,interval_ms=1,min_count=2)
                return await call('archive_event_repeats',**dict(opts,**kw))
            frequent=await repeats()
            assert frequent['partial'] and frequent['invalid_rows']==1 and frequent['ambiguous_rows']==2
            assert frequent['groups_over_threshold']==1 and 'PRIVATE_LABEL' not in str(frequent)
            a,b=frequent['groups']
            assert a['item_id']==101 and a['peak_boundary_ids']==[1,3] and a['observed_reactivations']==0
            assert b['item_id']==102 and b['activation_count']==1 and b['ambiguous_rows']==2
            scoped=await repeats(selection=dict(start_ms=1,stop_ms=2,item_ids=[101]))
            assert not scoped['partial'] and scoped['total_groups']==1
            await repeats(archive_sha256='changed',error='event archive changed')
            await repeats(interval_ms=0,error='interval')
            await repeats(min_count=1,error='threshold')
            async def cycles(**opts):
                return await call('archive_event_cycles',archive='events',archive_sha256=pin,selection=opts)
            rows=page['rows'][:]
            while page['next_offset'] is not None:
                page=await journal(offset=page['next_offset'],limit=3,archive_sha256=pin)
                rows.extend(page['rows'])
            assert [r['record_id'] for r in rows]==[9,8,7,6,5,4,2,3,1]
            assert len((await journal(selection=dict(contains='%'),event='cleared'))['rows'])==3
            assert not (await journal(selection=dict(min_severity=7)))['rows']
            out=await cycles()
            assert out['partial'] and out['paired_count']==3 and out['unpaired_rows']['ambiguous']==2
            assert out['unpaired_rows']['missing_key']==1 and out['overlap_ms']==1.9999
            good=await cycles(start_ms=1,stop_ms=5,item_ids=[101])
            assert not good['partial'] and good['peak_concurrent']==2 and good['paired_count']==2
            assert good['cycles'][1]['duration_ms']==0.9999
            assert (await cycles(start_ms=2,stop_ms=4))['unpaired_rows']['missing_activation']==2
            await journal(offset=1,error='pin subsequent')
            await journal(archive_sha256='wrong',error='archive changed')
            await journal(selection=dict(stop_ms=4),error='supply both')
            await journal(selection=dict(item_ids=[1,1]),error='distinct positive')
            args=dict(archive='events',archive_sha256=pin,period=dict(kind='day',date='1970-01-01',offset_minutes=0))
            report=await call('archive_event_report',**args)
            assert report['partial'] and report['transitions']==9 and len(report['groups'])==3
            assert report['totals']==dict(activated=6,cleared=3,paired=3,unmatched=3,active_ms=3,overlap_ms=1.9999,peak=3)
            saved=await call('archive_event_export',**args,report_id=report['report_id'])
            assert saved['totals']==report['totals'] and saved['partial']
            from openpyxl import load_workbook
            book=load_workbook(saved['files']['xlsx']['file'])
            assert book.active['G8'].value==3 and book.active['C8'].value==6
            assert all(cell.data_type!='f' for cells in book.active for cell in cells)
            book.close()
            assert Path(saved['files']['pdf']['file']).read_bytes().startswith(b'%PDF')
            await call('archive_event_export',**args,selection=dict(item_ids=[101]),
                       report_id=report['report_id'],error='event report changed')
            await call('archive_event_report',**args,selection=dict(start_ms=0,stop_ms=1),error='calendar period')
            rules=dict(interval_ms=1,min_count=2)
            extended=await call('archive_event_report',**args,repeat_rule=rules)
            assert dict(extended['repeats'],archive_sha256=extended['archive_sha256'],project_guid=extended['project_guid'])==frequent
            assert extended['totals']==report['totals']
            assert extended['report_id']!=report['report_id'] and 'repeats' not in report
            await call('archive_event_export',**args,repeat_rule=dict(rules,interval_ms=2),
                       report_id=extended['report_id'],error='event report changed')
            files=await call('archive_event_export',**args,report_id=extended['report_id'],repeat_rule=rules)
            book=load_workbook(files['files']['xlsx']['file'])
            assert len(book.sheetnames)==2 and book.worksheets[1]['F5'].value=='Да'
            assert book.worksheets[1]['F6'].value=='Нет' and book.worksheets[1]['G6'].value=='—'
            book.close()
            none=dict(args,selection=dict(min_severity=10),repeat_rule=rules)
            absent=await call('archive_event_report',**none)
            assert absent['repeats']['total_groups']==0
            empty_pdf=await call('archive_event_export',**none,report_id=absent['report_id'],format='pdf')
            assert Path(empty_pdf['files']['pdf']['file']).read_bytes().startswith(b'%PDF')
            monthly=await call('archive_event_report',**dict(args,period=dict(args['period'],kind='month')))
            assert monthly['totals']==report['totals'] and monthly['report_id']!=report['report_id']
            empty=await call('archive_event_report',**args,selection=dict(min_severity=7))
            assert not empty['transitions'] and empty['partial']
            other=folder/'values.db'
            with closing(sqlite3.connect(other)) as db:
                db.executescript("""create table sys_props(name,value);
                insert into sys_props values('SchemeVersion','6'),('ProjectID2','fixture');
                create table items(id,itemid,name,first_time,last_time);
                insert into items values(1,23,'Gauge',null,null),(2,27,'Pump',null,null);
                create table data_raw(archive_itemid,layer,source_time,value,status_code);
                create table skipped_data_regions(archive_itemid,layer,t_start,t_end);""")
                db.execute("insert into items values(3,28,'Level',null,null)")
                for t,v in [(5000,2),(10000,4),(30000,3),(40000,2)]:
                    db.execute('insert into data_raw values(3,0,?,?,0)',(origin+t,v))
                for when,status in [(9999,0),(10000,0),(10001,0),(10001,1),(14000,0x00A80000)]:
                    db.execute('insert into data_raw values(1,0,?,34,?)',(origin+when,status))
                db.execute('insert into data_raw values(2,0,?,0,0)',(origin+9998,))
                db.execute('insert into skipped_data_regions values(2,0,?,?)',(origin+9999,origin+10000))
                db.commit()
            args=dict(events='events',events_sha256=pin,data='values',record_ids=[1,3],archive_ids=[1,2],radius_ms=1,
                      data_sha256=(await call('archive_items',archive='values'))['archive_sha256'])
            pair=await call('archive_overview',data='values',events='events')
            assert pair['pair_state']=='overlap' and pair['intersection']['span_ms']==3
            assert pair['data']['records']==10 and pair['data']['status_zero']==8
            assert pair['data']['shutdown_markers']==1 and pair['data']['remaining_statuses']==1
            assert pair['events']['activated']==6 and pair['events']['cleared']==3
            assert pair['data']['archive_sha256']==args['data_sha256'] and pair['events']['archive_sha256']==pin
            assert 'PRIVATE_LABEL' not in str(pair) and 'Давление' not in str(pair)
            single=await call('archive_overview',events='events')
            assert single['pair_state']=='single' and single['events']['window']['stop_ms']==5
            await call('archive_overview',events='events',data='Events',error='different copies')
            await call('archive_overview',events='values',error='unsupported event archive')
            async def context(**kw):
                return await call('archive_event_context',**dict(args,**kw))
            first,second=(await context())['records']
            x,y=first['signals']
            assert x['before']['offset_ms']==-0.0001 and x['exact']['usable'] and x['exact']['offset_ms']==0
            assert x['after']['duplicate'] and not x['after']['usable'] and x['after']['value'] is None
            assert y['before']['skipped'] and not y['before']['usable'] and y['after'] is None
            assert second['signals'][0]['exact']['duplicate'] and second['signals'][0]['after']['shutdown']
            rule=dict(archive_alarm=1,archive_id=3,direction='high',threshold=4.0,hysteresis=1.0,max_gap_ms=3,radius_ms=4)
            async def audit(**kwargs):
                base={k:v for k,v in args.items() if k not in ('archive_ids','radius_ms','record_ids')}
                return await call('archive_event_thresholds',**dict(dict(base,record_ids=[1,6],rule=rule),**kwargs))
            matched=await audit()
            assert matched['observed']==2
            assert [r['intervals'][0]['to_ms'] for r in matched['records']]==[0,0]
            shared=await audit(record_ids=[1,3])
            assert all(x['status']=='shared' for x in shared['records']) and not shared['observed']
            await audit(record_ids=[1,2],error='specified archive alarm')
            await audit(data_sha256='stale',error='data archive changed')
            await audit(events_sha256='stale',error='event archive changed')
            await audit(record_ids=[1,1],error='distinct')
            await context(archive_ids=[1,1],error='distinct')
            await context(record_ids=[42],error='unknown or duplicate')
            await context(events_sha256='bad',error='event archive changed')
            await context(data_sha256='bad',error='data archive changed')
            with closing(sqlite3.connect(other)) as db:
                db.execute("update sys_props set value='other' where name='ProjectID2'")
                db.commit()
            new=(await call('archive_items',archive='values'))['archive_sha256']
            await context(data_sha256=new,error='different archive projects')
            async def state(sql):
                with closing(sqlite3.connect(other)) as db:
                    db.executescript(sql)
                    db.commit()
                return (await call('archive_overview',events='events',data='values'))['pair_state']
            assert await state('')=='different_projects'
            assert await state("update sys_props set value='fixture' where name='ProjectID2'; update data_raw set source_time=source_time+100000;")=='disjoint'
            assert await state("delete from data_raw")=='empty'
            with closing(sqlite3.connect(path)) as db:
                db.execute('delete from events_recs')
                db.execute('delete from skipped_events_intervals')
                db.execute('insert into events_alarms values(4,101)')
                for rec,alarm,t,on,op in [(10,1,1,1,1),(11,1,2,1,2),(12,4,10001,10001,1),
                                          (13,4,10004,10001,2),(14,1,20002,20002,1)]:
                    db.execute('insert into events_recs(RecId,ArchiveAlarmId,Time,ActiveTime,InActiveTime,UpdateType,Severity,Message,Acked) values(?,?,?,?,?,?,?,?,?)',
                               (rec,alarm,origin+t,origin+on,origin+t if op==2 else 0,op,3,'A',0))
                db.commit()
            pin=(await journal())['archive_sha256']
            g=(await repeats())['groups'][0]
            assert g['peak_in_interval']==2 and g['peak_boundary_ids']==[10,12]
            assert g['observed_reactivations']==2 and g['shortest_return_ms']==0.9998
            assert (await repeats(interval_ms=3,min_count=3))['groups_over_threshold']==1
            path.with_suffix('.db-wal').touch()
            await call('archive_overview',events='events',error='closed standalone')
            await journal(error='closed standalone')
with tempfile.TemporaryDirectory() as tmp:asyncio.run(test(Path(tmp).resolve()))
print('PASS schema 14, event pages, exact keys, incomplete pairs, identity exclusion, gap flags and WAL rejection')
