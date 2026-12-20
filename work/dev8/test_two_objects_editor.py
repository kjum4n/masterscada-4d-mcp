import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
from test_pen_editor import request
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import runtime_online as api
import native_design as design

async def test(rev,sources,signals,lab):
    async with client.connect(profile='design') as (_,call):
        defs=[dict(name='LevelAlarm',message='Same level',severity=8,source=i) for i in sources]
        args=dict(expected_revision=rev,definitions=defs)
        plan=await call('native_alarm_create_plan',**args)
        assert plan['created_count']==2 and not plan['saved']
        result=await call('native_alarm_create_apply',**args,plan_id=plan['plan_id'])
        child=result['revision']
        alarms=[r['alarm'] for r in result['results']]
        assert result['saved'] and result['created_count']==2
        assert len({r['owner'] for r in alarms})==2
        assert (await call('native_alarm_bindings',expected_revision=child,ids=[r['id'] for r in alarms]))['alarms']==alarms
        assert (await call('native_alarm_create_plan',expected_revision=child,definitions=defs))['created_count']==0
        print('PASS identical messages on distinct parents, bindings, readback and no-op',flush=True)
        if '--runtime' in sys.argv:
            if os.getenv('MS4D_TRUSTED_TEST_HOST')!='1':raise RuntimeError('Trusted host opt-in required')
            source=lab/'native'/child/'Examples'
            with s.stage_from(source,s.digest(source)) as runtime:
                folder=design.n.st.build(s,runtime)
                outputs=[[x['id'],x['name'],x['type']] for x in signals]
                version=json.loads((folder/'cfg/ProjInfo.json').read_bytes())['VersionEditsInfo']['ProjectVersion']
                os.environ['MS4D_DIAGNOSTIC_PROFILE']=json.dumps(dict(url=api.URL,project_id=s.DEMO_GUID,
                    version=str(version),tags={k:[i,t] for i,k,t in outputs}))
                await inspect(folder,outputs)
                (lab/'archives').mkdir(exist_ok=True)
                shutil.copyfile(s.local(folder/'bench/EventsData.db'),lab/'archives/events.db')
                shutil.copyfile(s.local(folder/'bench/data.db'),lab/'archives/values.db')
                async with client.connect(profile='archives') as (_,read):
                    summary=await read('archive_overview',data='values',events='events')
                    assert summary['pair_state']=='overlap' and summary['intersection']['span_ms']>0
                    assert summary['events']['activated']>=4 and summary['events']['cleared']>=4
                    assert summary['data']['status_zero']>=4
                    print('PASS two local archives',summary['events']['records'],summary['data']['records'],summary['intersection']['span_ms'],flush=True)
                    pin,cycles=await closed_events(read,[r['id'] for r in alarms])
                    index=await read('archive_items',archive='values')
                    assert summary['data']['archive_sha256']==index['archive_sha256']
                    assert summary['events']['archive_sha256']==pin['archive_sha256']
                    level=next(r['id'] for r in signals if r['name']=='Level')
                    key=next(r['archive_id'] for r in index['items'] if r['parameter']==level)
                    events=[c['clear_id'] for c in cycles['cycles'][:4]]
                    context=await read('archive_event_context',events='events',events_sha256=pin['archive_sha256'],
                                       record_ids=events,data='values',data_sha256=index['archive_sha256'],archive_ids=[key])
                    assert [r['record_id'] for r in context['records']]==events
                    first_alarm=next(x['id'] for x in alarms if sources[0] in [r['id'] for r in x['providers']])
                    related=[r for r in cycles['cycles'] if r['item_id']==first_alarm]
                    assert len(related)>=2
                    ids=[i for r in related for i in (r['activation_id'],r['clear_id'])]
                    audit=await read('archive_event_thresholds',events='events',events_sha256=pin['archive_sha256'],
                                     record_ids=ids,data='values',data_sha256=index['archive_sha256'],
                                     rule=dict(archive_alarm=related[0]['archive_alarm'],archive_id=key,direction='high',
                                               threshold=400.0,max_gap_ms=2500,radius_ms=2900))
                    print('Observed level crossings',[(r['transition'],r['status'],r['intervals']) for r in audit['records']],flush=True)
                    assert audit['observed']==len(ids)
                    spans=[r['signals'][0] for r in context['records']]
                    assert all(r['before'] and r['before']['usable'] and r['before']['offset_ms']<0 for r in spans),spans
                    assert all(r['after'] and r['after']['usable'] and r['after']['offset_ms']>0 for r in spans),spans
                    print('PASS before and after event, closed pair',[(r['before']['offset_ms'],r['after']['offset_ms']) for r in spans],flush=True)
                async with client.connect(profile='reports') as (_,report):
                    first=cycles['cycles'][-1]['activated']
                    period=dict(kind='shift',date=first[:10],start=first[11:13]+':00',hours=12,offset_minutes=0)
                    rule=dict(interval_ms=12000,min_count=2)
                    preview=await report('archive_event_report',**pin,period=period,repeat_rule=rule)
                    assert preview['repeats']['groups_over_threshold']==2
                    assert preview['totals']['paired']==cycles['paired_count'] and len(preview['groups'])==2
                    assert preview['totals']['overlap_ms']==cycles['overlap_ms']
                    saved=await report('archive_event_export',**pin,period=period,report_id=preview['report_id'],repeat_rule=rule)
                    from openpyxl import load_workbook
                    book=load_workbook(saved['files']['xlsx']['file'])
                    sheet=book.worksheets[1]
                    assert sheet['B5'].value!=sheet['B6'].value and sheet['E5'].value==sheet['E6'].value==2
                    assert sheet['G5'].value>0 and sheet['G6'].value>0
                    book.close()
                    print('PASS two distinct item rows in repeat section',flush=True)
                    assert set(saved['files'])=={'xlsx','pdf'} and saved['totals']==preview['totals']
                    print('PASS closed event report, PDF and XLSX',saved['totals'],flush=True)
        undo=dict(expected_revision=child,target_revision=rev)
        restore=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=restore['plan_id']))['switched']
        print('PASS restored test revision',flush=True)

async def closed_events(read,ids):
    args=dict(archive='events',selection=dict(min_severity=8,item_ids=ids,contains='Same level'))
    first=await read('archive_event_journal',**args,limit=2)
    pin=dict(args,archive_sha256=first['archive_sha256'])
    rows=first['rows'][:]
    page=first
    while page['next_offset'] is not None:
        page=await read('archive_event_journal',**pin,limit=2,offset=page['next_offset'])
        rows.extend(page['rows'])
    assert len(rows)>=8 and len({r['record_id'] for r in rows})==len(rows)
    assert {r['item_id'] for r in rows}==set(ids)
    pairs=await read('archive_event_cycles',**pin)
    frequent=await read('archive_event_repeats',**pin,interval_ms=12000,min_count=2)
    assert frequent['groups_over_threshold']==2 and {g['item_id'] for g in frequent['groups']}==set(ids)
    assert all(g['observed_reactivations']>=1 and g['shortest_return_ms']>0 for g in frequent['groups'])
    print('PASS closed repeat groups for identical messages',[(g['activation_count'],g['peak_in_interval'],
           g['shortest_return_ms']) for g in frequent['groups']],flush=True)
    assert pairs['paired_count']>=4 and pairs['peak_concurrent']==2 and pairs['overlap_ms']>5000
    print('PASS closed schema-14 events',len(rows),pairs['paired_count'],pairs['overlap_ms'],flush=True)

    return pin,pairs

async def inspect(folder,outputs):
    async with client.connect(profile='runtime') as (_,call):
        with ThreadPoolExecutor(max_workers=1) as worker:
            work=worker.submit(design.n.demo_bench.run,s,folder,outputs,{'finish':[0,265]}, {},
                               judge=lambda rows:dict(samples=len(rows)),diagnostics=True)
            trace=folder/'bench/trace.jsonl'
            while not trace.exists() or trace.stat().st_size<40:
                if work.done():raise RuntimeError(work.result())
                await asyncio.sleep(.1)
            live=await call('runtime_alarm_trace',seconds=11,min_severity=8,by_object=True)
            assert not live['ambiguous'] and not live['unmatched_clears'] and not live['unresolved_objects']
            assert live['peak_active']==2 and not live['active']
            assert [x['active_count'] for x in live['events']]==[1,2,1,0]
            print('PASS live simultaneous transitions per parent',flush=True)
            await asyncio.sleep(3)
            journal=await call('runtime_alarm_journal',seconds=30,min_severity=8,by_object=True)
            selection=dict(seconds=30,end_ms=journal['window']['end_ms'])
            paths=sorted({r['object_path'] for r in journal['rows']})
            assert len(paths)==2 and all(r['message']=='Same level' for r in journal['rows'])
            assert {k.split('.')[-1] for k in paths}=={'ProcessBench','SecondBench'}
            assert set(paths)=={r['object_path'] for r in live['events']}
            current=await call('runtime_active_alarms',min_severity=8,by_object=True)
            assert sorted(r['object_path'] for r in current['active'])==paths
            selected=await call('runtime_active_alarms',min_severity=8,object_path=paths[0])
            assert [r['object_path'] for r in selected['active']]==paths[:1]
            repeats=await call('runtime_alarm_repeats',by_object=True,seconds=30,min_severity=8,interval_ms=12000,min_count=2)
            assert repeats['groups_over_threshold']==2 and {g['object_path'] for g in repeats['groups']}==set(paths)
            print('PASS refresh, exact parent filter and repeated transitions per parent',flush=True)
            rules=[dict(message='Same level',severity=8,object_path=k) for k in paths]
            checked=await call('runtime_alarm_check',expected=rules,**selection)
            assert checked['passed'] and all(r['activated'] and r['cleared'] for r in checked['checks'])
            missing=await call('runtime_alarm_check',expected=[dict(rules[0],object_path=paths[0]+'.Other')],**selection)
            assert not missing['passed'] and missing['checks'][0]['result']=='other_object_only'
            cycles=await call('runtime_alarm_cycles',by_object=True,min_severity=8,**selection)
            paired=cycles['paired_only']
            assert {r['object_path'] for r in cycles['cycles']}==set(paths)
            assert paired['peak_concurrent']==2 and paired['overlap_ms']>5000
            overlap=cycles['object_overlap']
            assert overlap['object_count']==overlap['peak_objects']==2 and overlap['pair_count']==1
            assert overlap['multiple_objects_ms']==overlap['pairs'][0]['overlap_ms']==paired['overlap_ms']
            assert {r['object_path'] for r in overlap['objects']}==set(paths)
            print('PASS distinct-object overlap',overlap['multiple_objects_ms'],flush=True)
            for path in paths:
                view=await call('runtime_event_context',tags=['Level'],object_path=path,min_severity=8,**selection)
                assert view['matched']>=2 and all(r['object_path']==path for r in view['records'])
            print('PASS two owner paths, identical messages, excluded other object, overlap',paired['overlap_ms'],flush=True)
            await asyncio.sleep(6)
            twice=await call('runtime_alarm_cycles',by_object=True,seconds=30,min_severity=8)
            assert twice['paired_count']>=4 and twice['paired_only']['peak_concurrent']==2
            assert twice['object_overlap']['pairs'][0]['overlap_ms']==twice['paired_only']['overlap_ms']
            for parent in paths:
                complete=[c for c in twice['cycles'] if c['object_path']==parent]
                assert len(complete)>=2 and len({c['activated'] for c in complete})==len(complete)
            print('PASS repeated complete cycles, distinct archive numbers',twice['paired_count'],
                  len({c['archive_alarm'] for c in twice['cycles']}),flush=True)
            stopped=work.result()
            assert stopped['stopped'] and stopped['imitation'] and not stopped['tag_writes']
            assert (await call('runtime_status'))['connection']=='disconnected'
            print('PASS Runtime stopped, no tag writes',flush=True)

req=request()
unit=deepcopy(req['steps'][3])
unit['parent']=['SecondBench']
unit['unit']['name']='SecondModel'
device=dict(deepcopy(req['steps'][1]),name='SecondBench')
req['steps'][5:5]=[device,unit]
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        sources=[next(x['id'] for x in verified['results'][i]['parameters'] if x['name']=='Mid') for i in (1,5)]
        with tempfile.TemporaryDirectory(dir=s.lab/'jobs') as tmp:
            dest=Path(tmp).resolve()
            (dest/'outputs').mkdir()
            for f in (root/'outputs').glob('*.py'):
                assert f.resolve()==f and f.stat().st_nlink==1
                shutil.copyfile(f,dest/'outputs'/f.name)
            client.entry=dest/'outputs/masterscada_mcp.py'
            lab=dest/'work/dev8/lab'
            shutil.copytree(s.lab/'bin',lab/'bin')
            shutil.copytree(s.lab/'Configs',lab/'Configs')
            (lab/'user').mkdir()
            (lab/'jobs').mkdir()
            (lab/'current.txt').write_text('baseline')
            rev=stage.name
            folder=lab/'native'/rev/'Examples'
            shutil.copytree(stage/'Examples',folder)
            receipt=json.dumps(dict(revision=rev,files={x:s.sha(stage/'Examples'/x) for x in s.FILES},parent=None,rows=[]))
            for name in (rev+'.json','active.json'):(lab/'native'/name).write_text(receipt)
            asyncio.run(test(rev,sources,verified['results'][1]['parameters'],lab))
