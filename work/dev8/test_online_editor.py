"""Opt-in integration test using a temporary synthetic ST project. No physical I/O."""
import sys,os,json,time,asyncio,shutil,tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
here=Path(__file__).resolve().parent
sys.path[:0]=[str(here.parents[1]/'outputs'),str(here)]
import native_design as d
import runtime_online as api
from client import connect
store=d.store
cfg=dict(screen=dict(fill='#FFF3F7F9'),graphic=dict(font_size=16),
             trend=dict(ticks=6,axis_width=2),journal=dict(show_legend=True,show_toolbar=True),
             archive=dict(deadband=1.5,min_ms=1000,max_ms=240000),
             alarm=dict(message='Bench threshold',severity=4))
scale=dict(scaling=True,raw_min=0,raw_max=10000,scaled_min=0,scaled_max=1200)

def main():
    if not __debug__ or os.getenv('MS4D_TRUSTED_TEST_HOST')!='1':raise RuntimeError('Trusted host opt-in required')
    req=d.fixture(cfg,scale)
    steps={s['op']:s for s in req['steps']}
    unit=steps['structured']['unit']
    for k in ['Frozen','SimQuality','Held','Paused','Interlock']:
        steps['object']['parameters'].append(dict(name=k,type='BOOL',value='False'))
        unit['variables'].append(dict(name=k,direction='output',type='BOOL',initial='False'))
    unit['body']+='\nFrozen := TRUE;\nSimQuality := ScanNo MOD 20 < 10;'
    steps['object']['parameters'].append(dict(name='Confirm',type='INT',value='0'))
    unit['variables'].append(dict(name='Confirm',direction='output',type='INT',initial='0'))
    unit['body']+='\nHeld := TRUE;\nPaused := TRUE;\nIF ScanNo < 23 THEN Confirm := ScanNo; END_IF;'
    unit['body']+='\nInterlock := (ScanNo MOD 100 >= 25) AND (ScanNo MOD 100 < 75);'
    steps['design_test']['design'].update(seed_alarm=True,seed_archive=True,seed_scale='--scale' in sys.argv)
    with store.editor_lock():
        src,base=store.checked('baseline')
        with store.stage_from(src,base['sha256']) as stage:
            store.invoke(stage.name,'apply',req)
            saved=store.invoke(stage.name,'verify',req)
            assert not saved['changed']
            folder=d.n.st.build(store,stage)
            outputs=[[x['id'],x['name'],x['type']] for x in saved['results'][1]['parameters']]
            version=json.loads((folder/'cfg/ProjInfo.json').read_bytes())['VersionEditsInfo']['ProjectVersion']
            os.environ['MS4D_DIAGNOSTIC_PROFILE']=json.dumps(dict(url=api.URL,project_id=store.DEMO_GUID,
                version=str(version),event_archive=72083,confirmations=dict(Held='ScanNo',Paused='Confirm'),tags={k:[i,t] for i,k,t in outputs}))
            asyncio.run(exercise(folder,outputs))

async def exercise(folder,outputs):
    with ThreadPoolExecutor(max_workers=1) as executor:
        async with connect(profile='runtime') as (_,call):
            async def start(root,stop,judge):
                work=executor.submit(d.n.demo_bench.run,store,root,outputs,{'finish':[0,stop]}, {},
                                     judge=judge,diagnostics=True)
                trace=root/'bench/trace.jsonl'
                while not trace.exists() or trace.stat().st_size<40:
                    if work.done():raise RuntimeError(work.result())
                    await asyncio.sleep(.1)
                return work
            if '--scale' in sys.argv:
                work=await start(folder,190,lambda rows:dict(scans=len(rows)))
                observations=[]
                seen={'ActiveHi':set(),'ActiveLo':set()}
                for i in range(6):
                    data=await call('runtime_scale_read',tags=['Level','Raw'],seconds=2)
                    assert data['connection']=='connected',data
                    row=data['tags']['Level']
                    limits={k:r['value'] for k,r in row['scale'].items()}
                    print('Observed scale',row['last']['value'],limits,flush=True)
                    observations.append(limits)
                    for flag in seen:
                        states=row['activity'].get(flag,{})
                        if states.get('observed_true'):seen[flag].add(True)
                        if states.get('observed_false'):seen[flag].add(False)
                cycles=await call('runtime_alarm_cycles',seconds=60,min_severity=500,page_size=3,pages=8)
                assert not cycles['possibly_more'] and cycles['pages']>=2
                labels={r['message'] for r in cycles['cycles']}
                assert {'Synthetic upper limit','Synthetic lower limit'}<=labels
                assert all(r['severity']==500 and 0<r['duration_ms']<5000 for r in cycles['cycles'])
                assert cycles['paired_only']['overlap_ms']==0
                print('PASS archived AI alarms',cycles['paired_count'],cycles['paired_only'],flush=True)
                assert work.result()['stopped']
                assert all(x.get('Hi')==850 and x.get('Lo')==180 for x in observations)
                assert all(values=={True,False} for values in seen.values()),seen
                print('PASS AI scale bounds, both active flag states and Runtime shutdown')
                return
            work=await start(folder,355,lambda rows:d.judge_packets(rows,scale))
            first=await verify_source(call)
            await check(work,call)
            await group_after_stop(folder,outputs)
            assert await call('runtime_watch',tags=['Held'])==dict(connection='disconnected')
            with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
                replay=Path(tmp)
                shutil.copytree(folder/'cfg',replay/'cfg')
                second=await start(replay,65,lambda rows:dict(scans=len(rows)))
                restored=await verify_source(call)
                assert restored>first
                stats=await call('runtime_metrics')
                assert stats['transport']['recoveries']>=1 and stats['transport']['outages']>=1
                assert stats['methods']['HistoryReadRaw']['calls']>=2 and 'Level' not in str(stats)
                assert (await call('runtime_metrics'))==stats
                print('PASS recovery counters',stats['transport'],flush=True)
                print('Restored after restart, independent confirmation',first,restored,flush=True)
                assert (await asyncio.wrap_future(second))['stopped']
                assert (await call('runtime_quality_review',tags=['Level']))=={'connection':'disconnected'}
                assert (await call('runtime_status'))['connection']=='disconnected'

async def group_after_stop(folder,outputs):
    import client
    from datetime import datetime
    from unittest.mock import patch
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        root=Path(tmp).resolve()
        target=root/'outputs'
        target.mkdir()
        for f in client.entry.parent.glob('*.py'):
            assert f.resolve()==f and f.is_file() and f.stat().st_nlink==1
            shutil.copyfile(f,target/f.name)
        lab=root/'work/dev8/lab'
        (lab/'archives').mkdir(parents=True)
        (lab/'jobs').mkdir()
        (lab/'current.txt').write_text('baseline')
        shutil.copyfile(store.local(folder/'bench/data.db'),lab/'archives/states.db')
        with patch.object(client,'entry',target/client.entry.name):
            async with connect(profile='archives') as (_,read):
                catalog=await read('archive_items',archive='states')
                ids={label:i for i,label,_ in outputs}
                items=[next(row for row in catalog['items'] if row['parameter']==ids[x]) for x in ('Fault','Interlock')]
                start=datetime.fromisoformat(min(row['first'] for row in items))
                period=dict(kind='shift',date=start.date().isoformat(),start=start.strftime('%H:%M'),hours=1,offset_minutes=0)
                args=dict(archive='states',archive_sha256=catalog['archive_sha256'],period=period,
                          channels=[dict(archive_id=r['archive_id'],label=label,max_gap_ms=6500)
                                    for r,label in zip(items,('Fault','Interlock'))])
                for required in (1,2):
                    group=await read('archive_group_duty',**args,required=required)
                    hist=group['by_active_count_ms']
                    assert all(t>0 for t in hist) and group['below_segments']>0
                    assert abs(sum(hist)+group['count_unknown_ms']-3600000)<0.001
                    assert group['met_ms']>=sum(hist[required:])-0.001
                    assert group['below_ms']>=sum(hist[:required])-0.001
                    assert group['uncertain_ms']>3500000
                    print('PASS stopped archive group',required,hist,group['below_segments'],group['uncertain_ms'],flush=True)
            async with connect(profile='reports') as (_,save):
                from openpyxl import load_workbook
                saved=await save('archive_group_export',**args,required=2,report_id=group['report_id'])
                files=saved['files']
                book=load_workbook(files['xlsx']['file'])
                assert abs(book.active['B6'].value*1000-group['below_ms'])<0.001
                assert abs(book.worksheets[1]['B7'].value*1000-hist[2])<0.001
                book.close()
                assert Path(files['pdf']['file']).read_bytes().startswith(b'%PDF')
                print('PASS combined state exports on stopped archive',flush=True)

async def verify_source(call):
    res=await call('runtime_watch',tags=['Held','Paused','Frozen'],seconds=3,stale_ms=450)
    assert res['connection']=='connected',res
    tags=res['tags']
    assert set(tags)=={'Held','Paused','Frozen'} and all(t['sample']['value'] is True for t in tags.values())
    states={k:v['source_freshness'] for k,v in tags.items()}
    print('Identical values, independent source states',states,flush=True)
    assert states==dict(Held='fresh',Paused='stale',Frozen='unknown'),res
    return tags['Held']['confirmation_utc']

async def check(work,call):
        status=await call('runtime_status')
        assert status['connection']=='connected' and status['project_id']==store.DEMO_GUID
        print('Project verified, version',status['project_version'],flush=True)
        await call('runtime_read',tags=['NotAllowed'],error='allowed aliases')
        obs=await call('runtime_read',tags=['ScanNo','Level','Frozen','SimQuality'],samples=12,stale_ms=250)
        assert obs['connection']=='connected',obs['connection']
        tags=obs['tags']
        for name in ['Level','ScanNo','SimQuality']:
            samples=tags[name]['samples']
            assert len({s['value'] for s in samples})>=2 and samples[-1]['source_ms']>samples[0]['source_ms']
            print(name,'changes',len(samples),'source',samples[-1]['source_utc'],'quality',samples[-1]['quality'],flush=True)
        assert tags['Frozen']['samples'][-1]['freshness']=='stale'
        assert tags['ScanNo']['samples'][-1]['freshness']=='fresh'
        print('Fresh and stale in the same connected read',flush=True)
        trace=await call('runtime_alarm_trace',seconds=7)
        assert trace['connection']=='connected' and not trace['pending'] and not trace['truncated'],trace
        assert trace['peak_active']==2 and not trace['ambiguous'] and not trace['unmatched_clears'],trace
        count=[e['active_count'] for e in trace['events']]
        assert count[:4]==[1,2,1,0] and not trace['active'],trace
        for name in ['Bench interlock','Bench threshold']:
            pair=[r for r in trace['events'] if r['message']==name]
            assert len(pair)==2 and pair[0]['active'] and not pair[1]['active']
            assert pair[0]['active_since']==pair[1]['active_since']
        print('Dual alarm activation and clear',count,flush=True)
        found=False
        for _ in range(11):
            events=await call('runtime_active_alarms')
            assert events['connection']=='connected',events
            if any(e['message']=='Bench threshold' and e['severity']==4 for e in events['active']):
                found=True
                break
        assert found,'Missing test alarm'
        print('Active alarm detected',flush=True)
        hist=await call('runtime_history',tag='Level',seconds=10,limit=3)
        assert hist['connection']=='connected',hist
        pts=hist['samples']
        assert 2<=len(pts)<=3 and pts[-1]['source_ms']>pts[0]['source_ms']
        assert all(x['quality_code']==0 and x['quality']=='good' for x in pts)
        print('Raw history',len(pts),'quality codes',[x['quality_code'] for x in pts],flush=True)
        args=dict(tag='Level',seconds=20,limit=2)
        page=await call('runtime_history_page',**args)
        assert page['connection']=='connected' and page['total']>3,page
        total=page['total']
        points=page['samples'][:]
        until=page['end_utc']
        while page['next_cursor']:
            page=await call('runtime_history_page',**args,cursor=page['next_cursor'])
            assert page['offset']==len(points) and page['total']==total and page['end_utc']==until
            points.extend(page['samples'])
        assert len(points)==len({x['source_ms'] for x in points})==total
        assert [x['source_ms'] for x in points]==sorted(x['source_ms'] for x in points)
        assert {(x['source_ms'],x['value']) for x in pts}<={(x['source_ms'],x['value']) for x in points}
        print('Archive snapshot pages',total,'rows without overlap',flush=True)
        summary=await call('runtime_trend_review',tag='Level',seconds=20,gap_ms=2000,bins=5)
        assert 'session' not in summary and 'samples' not in summary
        assert summary['quality']['good']>=total and summary['stats']['maximum']>=max(x['value'] for x in points)
        assert sum(b['records'] for b in summary['buckets'])==summary['records']
        print('Trend buckets',len(summary['buckets']),'quality',summary['quality'],flush=True)
        chosen=['Level','Raw','Frozen']
        meta=await call('runtime_archive_catalog',tags=chosen)
        print('Archive states',{k:x['state'] for k,x in meta['tags'].items()},flush=True)
        assert meta['tags']['Raw']['state']==meta['tags']['Level']['state']=='indexed'
        assert meta['tags']['Frozen']['state'] in ('no_time_bounds','unavailable')
        profile=api.profile()
        def expected_tag(name):
            i,t=profile['tags'][name]
            return dict(id=i,type=t)
        inputs=[expected_tag(tag) for tag in chosen]
        checked=await call('runtime_archive_check',expected=inputs,seconds=20,min_good=3)
        print('Archive input checks',[(r['alias'],r['issues'],r.get('unique_good')) for r in checked['checks']],flush=True)
        assert not checked['passed'] and all(r['passed'] for r in checked['checks'][:2])
        assert not checked['checks'][2]['passed']
        strict=await call('runtime_archive_check',expected=inputs[:2],seconds=20,max_gap_ms=100)
        assert all('gap_over_limit' in x['issues'] for x in strict['checks'])
        await call('runtime_archive_check',expected=[dict(inputs[0],type='BOOL')],error='archive ID or type')
        series=await call('runtime_trend_set',tags=chosen,seconds=20,bins=6)
        assert len(series['axis'])==6 and series['tags']['Frozen']['buckets']==[]
        def extrema(alias):
            values=series['tags'][alias]
            assert values['records']>=3 and len(values['buckets'])==6
            assert values['records']==sum(b['samples'] for b in values['buckets'])
            return max(b['maximum'] for b in values['buckets'] if b['good'])
        assert 600<extrema('Level')<1200 and 5000<extrema('Raw')<10000
        print('PASS two aligned trends and a signal without history',flush=True)
        relation=dict(reference='Raw',measured='Level',gain=0.12,absolute_tolerance=0.01,seconds=20)
        paired=await call('runtime_trend_compare',**relation)
        print('Paired trends',paired,flush=True)
        assert paired['verdict']=='within_tolerance' and paired['paired']>=3
        shifted=await call('runtime_trend_compare',**relation,bias=1)
        assert shifted['verdict']=='deviation' and shifted['outside']==shifted['paired']>0
        print('PASS shifted trend detected',shifted['outside'],flush=True)
        table_args=dict(pens=[dict(tag='Raw',mode='line'),dict(tag='Level',mode='step'),dict(tag='Frozen')],
                        seconds=20,max_gap_ms=2000,step_ms=250,limit=37)
        page=await call('runtime_trend_table',**table_args)
        assert page['total']==81 and 'session' not in page
        lines=page['rows'][:]
        while page['next_cursor']:
            page=await call('runtime_trend_table',**table_args,cursor=page['next_cursor'])
            assert page['offset']==len(lines)
            lines.extend(page['rows'])
        assert len(lines)==81 and all(b['time_ms']-a['time_ms']==250 for a,b in zip(lines,lines[1:]))
        assert all(r['cells']['Frozen']['origin']=='missing' for r in lines)
        for name,mode in [('Raw','line'),('Level','step')]:
            calculated=[r['cells'][name] for r in lines if r['cells'][name]['origin']==mode]
            assert calculated and all(x['estimated'] and 'quality' not in x for x in calculated)
            print('Table rows',name,mode,len(calculated),'of',len(lines),flush=True)
        exact=await call('runtime_trend_table',pens=[dict(tag='Raw'),dict(tag='Level')],seconds=20)
        assert any(all(c['origin']=='exact' and c['usable'] for c in r['cells'].values()) for r in exact['rows'])
        print('PASS exact table',exact['total'],'timestamps',flush=True)
        import io,csv
        text=''
        key=None
        while True:
            page=await call('runtime_trend_table',**table_args,output='csv_ru',cursor=key)
            assert page['header']==(key is None) and 'rows' not in page
            text+=page['csv']
            key=page['next_cursor']
            if key is None:break
        records=list(csv.DictReader(io.StringIO(text),delimiter=';'))
        assert len(records)==len({r['time_ms'] for r in records})==81 and all(r['Frozen.value']=='' for r in records)
        assert any(r['Raw.origin']=='line' and ',' in r['Raw.value'] for r in records)
        print('PASS inline CSV',len(records),'rows, one header, decimal commas and missing cells',flush=True)
        health=await call('runtime_event_archive_state')
        print('Event archive health',health,flush=True)
        assert health['connection']=='connected' and health['read']=='record_observed'
        assert 0<=health['latest_age_ms']<=60000 and 'message' not in str(health)
        journal=await call('runtime_alarm_history',seconds=60,limit=50)
        assert journal['connection']=='connected' and journal['records'],journal
        for label in ('Bench threshold','Bench interlock'):
            events=[r for r in journal['records'] if r['message']==label]
            clear=next(x for x in events if x['event']=='cleared')
            assert 4000<=clear['duration_ms']<=6000
            assert any(x['event']=='activated' and x['timestamp']==clear['active_since'] for x in events)
        expected=[dict(message='Bench interlock',severity=6),dict(message='Bench threshold',severity=4)]
        checked=await call('runtime_alarm_check',expected=expected,page_size=2,pages=8)
        assert checked['passed'] and all(r['activated'] and r['cleared'] for r in checked['checks'])
        wrong=await call('runtime_alarm_check',expected=[dict(expected[0],severity=4),dict(message='Absent',severity=4)])
        assert not wrong['passed'] and [r['result'] for r in wrong['checks']]==['wrong_priority','not_observed']
        short=await call('runtime_alarm_check',expected=expected,page_size=1,pages=1)
        assert not short['passed'] and short['possibly_more']
        print('PASS message checks, priorities, missing activation and incomplete window',flush=True)
        selected=await call('runtime_alarm_history',seconds=60,limit=50,min_severity=6)
        assert selected['records'] and all(x['message']=='Bench interlock' for x in selected['records'])
        print('Archived activations and clears',len(journal['records']),'filter verified',flush=True)
        filters=dict(seconds=60,limit=1,min_severity=6,max_severity=6,contains='INTERLOCK',output='csv_ru')
        chunks=[]
        key=None
        while True:
            piece=await call('runtime_alarm_journal',**filters,cursor=key)
            assert piece['connection']=='connected',piece['connection']
            assert not piece['window']['possibly_more'] and piece['header']==(key is None)
            assert piece['offset']==len(chunks) and piece['page_rows']==1
            chunks.append(piece['csv'])
            key=piece['next_cursor']
            if not key:break
        entries=list(csv.DictReader(io.StringIO(''.join(chunks)),delimiter=';'))
        assert len(entries)==piece['total']>=2
        assert all(row['message']=='Bench interlock' and row['severity']=='6' for row in entries)
        assert {'activated','cleared'}<={row['event'] for row in entries}
        clears=await call('runtime_alarm_journal',event='cleared',max_severity=4)
        assert clears['rows'] and all(row['event']=='cleared' and row['message']=='Bench threshold'
                                       and 4000<=row['duration_ms']<=6000 for row in clears['rows'])
        print('PASS archive journal',len(entries),'CSV pages, lower priority clears',clears['total'],flush=True)
        scoped=await call('runtime_alarm_journal',seconds=60,by_object=True)
        paths={x['object_path'] for x in scoped['rows']}
        assert len(paths)==1 and next(iter(paths)).endswith('.ProcessBench')
        obj=next(iter(paths))
        select=dict(seconds=60,end_ms=scoped['window']['end_ms'],object_path=obj)
        assert scoped['window']['unresolved_objects']==0
        pairs=await call('runtime_alarm_cycles',**select,page_size=2,pages=8)
        assert pairs['paired_count']>=2 and all(c['object_path']==obj for c in pairs['cycles'])
        # Repeated activations can share an archive alarm number. Validate both records of each cycle.
        keys={(c['archive_alarm'],c['activated']) for c in pairs['cycles']}
        assert len(keys)==pairs['paired_count']
        assert len({k[0] for k in keys})>=2
        for c in pairs['cycles']:
            transitions=[(x['event'],x['timestamp']) for x in scoped['rows'] if x['archive_alarm']==c['archive_alarm']
                         and x['object_path']==obj and x['message']==c['message'] and x['severity']==c['severity']
                         and x['active_since']==c['activated']]
            assert sorted(transitions)==[('activated',c['activated']),('cleared',c['cleared'])]
        print('Matched archive cycles and distinct numbers',len(keys),len({k[0] for k in keys}),flush=True)
        summary=await call('runtime_alarm_summary',**select,page_size=2,pages=8)
        assert summary['group_count']==2 and all(g['object_path']==obj for g in summary['groups'])
        empty=await call('runtime_alarm_journal',**dict(select,object_path=obj+'.Absent'))
        assert not empty['rows'] and empty['window']['examined']==scoped['window']['examined']
        print('PASS archived parent, two groups, exact exclusion, paired alarm numbers',pairs['paired_count'],flush=True)
        report=await call('runtime_alarm_summary',seconds=60,page_size=2,pages=8)
        print('Paged event summary',report,flush=True)
        assert report['pages']>=3 and not report['possibly_more'] and report['matched']>=len(journal['records'])
        assert report['group_count']==2 and all(g['activated']>=1 and g['timed_clears']>=1
            and 4000<=g['longest_ms']<=6000 for g in report['groups'])
        cycles=await call('runtime_alarm_cycles',seconds=60,page_size=2,pages=8)
        print('Archive cycles',cycles['paired_count'],cycles['paired_only'],cycles['unpaired_rows'],flush=True)
        assert cycles['pages']>=3 and not cycles['possibly_more']
        assert {x['message'] for x in cycles['cycles']}=={'Bench threshold','Bench interlock'}
        assert all(4000<=x['duration_ms']<=6000 for x in cycles['cycles'])
        assert cycles['paired_only']['peak_concurrent']==2 and cycles['paired_only']['overlap_ms']>0
        repeated=await call('runtime_alarm_repeats',seconds=60,page_size=2,pages=8,interval_ms=12000,min_count=2)
        print('Archive repeats',repeated['assessment'],[(x['message'],x['peak_in_interval'],x['shortest_clear_to_next_ms']) for x in repeated['groups']],flush=True)
        assert repeated['assessment']=='observed' and not repeated['possibly_more']
        assert any(x['threshold_reached'] and 4000<=x['shortest_clear_to_next_ms']<=6000 for x in repeated['groups']
                   if x['shortest_clear_to_next_ms'] is not None)
        cut=await call('runtime_alarm_cycles',seconds=60,page_size=1,pages=1)
        assert cut['partial'] and cut['possibly_more'] and not cut['cycles']
        limited=await call('runtime_alarm_summary',seconds=60,page_size=2,pages=1)
        assert limited['possibly_more'] and limited['examined']==2
        context=await call('runtime_event_context',tags=chosen,seconds=30,radius_ms=2000,min_severity=6)
        assert context['clock']=='server UTC' and not context['possibly_more']
        assert context['records'] and all(e['message']=='Bench interlock' for e in context['records'])
        # The newest clear can precede the next archive sample. Check the first complete test cycle.
        evidence=min((e for e in context['records'] if e['event']=='cleared'),key=lambda e:e['event_ms'])
        for key in ['Level','Raw']:
            signals=evidence['signals'][key]
            assert signals['before']['usable'] and signals['after']['usable']
            assert -2000<=signals['before']['offset_ms']<0<signals['after']['offset_ms']<=2000
        assert not any(evidence['signals']['Frozen'].values())
        print('PASS alarm context',evidence['signals']['Level'],flush=True)
        fixed=evidence['review_window']
        stamp=evidence['event_ms']
        assert fixed==dict(seconds=4,end_ms=stamp+2000)
        matched=await call('runtime_alarm_journal',event='cleared',min_severity=6,**fixed)
        assert [e['event_ms'] for e in matched['rows']]==[stamp]
        boundary=await call('runtime_alarm_journal',seconds=1,end_ms=stamp,event='cleared',min_severity=6)
        assert [e['event_ms'] for e in boundary['rows']]==[stamp]
        repeated=await call('runtime_event_context',tags=['Level','Raw'],radius_ms=2000,min_severity=6,**fixed)
        assert repeated['records'][0]['event_ms']==stamp
        view=dict(pens=[dict(tag=k) for k in ['Level','Raw']],**fixed)
        table=await call('runtime_trend_table',**view)
        assert table['rows'] and not table['next_cursor'] and table['start_ms']==stamp-2000
        by_time={row['time_ms']:row['cells'] for row in table['rows']}
        for tag in ['Level','Raw']:
            for slot,point in evidence['signals'][tag].items():
                if not point:continue
                cell=by_time[stamp+point['offset_ms']][tag]
                assert cell['origin']=='exact' and cell['value']==point['value']
                assert cell['quality_code']==point['quality_code']
        assert (await call('runtime_trend_table',**view))['rows']==table['rows']
        right=max(t for t in by_time if by_time[t]['Raw']['origin']=='exact')
        edge=await call('runtime_trend_table',pens=[dict(tag='Raw')],seconds=2,end_ms=right)
        assert edge['rows'][-1]['time_ms']==right
        print('PASS exact right edge, event and sample',flush=True)
        print('PASS event replay, one clear, repeatable trend',len(by_time),'rows, exact value and quality',flush=True)
        totals=await call('runtime_archive_totals',tags=chosen+['Fault'],seconds=20,max_gap_ms=6500,rates_per_hour=['Raw'])
        print('Archive totals',totals.get('tags',totals),flush=True)
        values=totals['tags']
        assert values['Raw']['integral_per_hour_input']>0 and 0<values['Level']['time_mean']<1200
        assert values['Frozen']['covered_ms']==0 and values['Frozen']['on_ms'] is None
        assert values['Fault']['on_ms']>0 and values['Fault']['off_ms']>0
        assert all(v['covered_ms']+sum(v['excluded_ms'].values())==20000 for v in values.values())
        print('PASS archive totals and excluded intervals',flush=True)
        pinned=totals['end_ms']
        report=await call('runtime_period_preview',tags=chosen+['Fault'],interval_ms=5000,seconds=20,end_ms=pinned,
                          max_gap_ms=6500,rates_per_hour=['Raw'])
        rows=report['rows']
        assert len(rows)==4 and all(r['end_ms']-r['start_ms']==5000 for r in rows)
        for tag,meta in report['tags'].items():
            cells=[r['cells'][tag] for r in rows]
            assert sum(x['count']+x['excluded'] for x in cells)==meta['records']
            assert all(x['covered_ms']+x['uncovered_ms']==5000 for x in cells)
        assert all(r['cells']['Frozen']['on_ms'] is None for r in rows)
        starts=sum(r['cells']['Fault']['rising_edges'] or 0 for r in rows)
        amount=sum(r['cells']['Raw']['integral_per_hour_input'] or 0 for r in rows)
        assert starts>=1 and amount>0
        rate='integral_per_hour_input'
        assert report['end_ms']==pinned and abs(amount-report['tags']['Raw']['totals'][rate])<1e-7
        def samples(meta):
            return (meta['records'],meta['first_sample_ms'],meta['last_sample_ms'],meta['samples_sha256'][:10])
        print('Latest snapshot totals',samples(values['Raw']),samples(report['tags']['Raw']),flush=True)
        if report['tags']['Raw']['samples_sha256']==values['Raw']['samples_sha256']:
            assert abs(amount-values['Raw'][rate])<1e-7
        pinned-=3000
        closed_args=dict(tags=['Raw'],seconds=20,end_ms=pinned,max_gap_ms=2000,rates_per_hour=['Raw'])
        closed=await call('runtime_archive_totals',**closed_args)
        buckets=await call('runtime_period_preview',**closed_args,interval_ms=5000)
        raw=closed['tags']['Raw']
        span=dict(tag='Raw',start_ms=closed['start_ms'],stop_ms=pinned+1,slice_ms=6500,limit=3)
        collected=[]
        pages=0
        parts=0
        cursor=None
        while True:
            part=await call('runtime_archive_range',**span,cursor=cursor)
            assert part['index_state']=='indexed' and part['connection']=='connected'
            assert all(part['slice_start_ms']<=v['source_ms']<part['slice_stop_ms'] for v in part['samples'])
            collected.extend(part['samples'])
            assert part['records_read']==len(collected)
            pages+=1
            parts+=int(part['slice_complete'])
            cursor=part['next_cursor']
            if not cursor:break
            assert pages<=20
        assert part['complete'] and parts==4 and pages>4
        assert api.sample_evidence(collected)['samples_sha256']==raw['samples_sha256']
        print('PASS archive time and record pages, matching sample digest',parts,pages,len(collected),flush=True)
        print('Closed snapshot totals',samples(raw),samples(buckets['tags']['Raw']),flush=True)
        assert raw['samples_sha256']==buckets['tags']['Raw']['samples_sha256']
        assert abs(raw[rate]-sum(r['cells']['Raw'][rate] or 0 for r in buckets['rows']))<1e-7
        import save_archive
        output,receipt=await save_archive.export(call,'bench','Raw',closed['start_ms'],pinned+1,6500,3)
        assert receipt['records']==len(collected) and receipt['pages']==pages and receipt['slices']==4
        with (output/'samples.csv').open(encoding='utf-8-sig',newline='') as f:
            import csv as archive_csv
            csv_points=list(archive_csv.DictReader(f,delimiter=';'))
        assert [int(r['source_ms']) for r in csv_points]==[p['source_ms'] for p in collected]
        print('PASS saved archive CSV exact timestamps',len(csv_points),flush=True)
        change_args=dict(columns=[dict(tag='Fault'),dict(tag='Raw',mode='last',primary=False),
                                  dict(tag='Level',primary=False)],seconds=20,deadband_ms=10,limit=1,end_ms=pinned)
        page=await call('runtime_change_preview',**change_args)
        assert page['end_ms']==pinned and page['columns']['Raw']['samples_sha256']==raw['samples_sha256']
        assert page['total']==page['columns']['Fault']['records']>=2 and page['total']<page['columns']['Raw']['records']
        changed=page['rows'][:]
        while page['next_cursor']:
            page=await call('runtime_change_preview',**change_args,cursor=page['next_cursor'])
            assert page['offset']==len(changed)
            changed.extend(page['rows'])
        assert all(r['cells']['Fault']['origin']=='exact' and r['cells']['Raw'].get('offset_ms',0)<=0 for r in changed)
        assert any(r['cells']['Raw']['origin']=='held' for r in changed)
        print('PASS change preview',len(changed),'rows from primary BOOL, raw records',page['columns']['Raw']['records'],flush=True)
        measures=[dict(label='Amount',unit='unit',op='flow',method='linear',per='hour',max_gap_seconds=2)]
        fleet=[dict(group='Station',name=t,tags=[t]) for t in ['Raw','Level']]
        import save_matrix
        request=dict(measures=measures,equipment=fleet,seconds=20,interval_seconds=5,end_ms=pinned)
        async def capture(name,**args):
            nonlocal matrix
            matrix=await call(name,**args)
            return matrix
        matrix=None
        previous=Path.cwd()
        with tempfile.TemporaryDirectory(dir=store.lab/'jobs') as folder:
            try:
                os.chdir(folder)
                output,receipt=await save_matrix.export(capture,request,'bench')
                assert receipt['repeat']==request and json.loads((output/'receipt.json').read_bytes())==receipt
                assert all((output/name).stat().st_size==info['size'] for name,info in receipt['files'].items())
            finally:os.chdir(previous)
        assert matrix['end_ms']==pinned and matrix['start_ms']==closed['start_ms']
        assert matrix['rows'][0]['channels'][0]['samples_sha256']==raw['samples_sha256']
        assert abs(matrix['rows'][0]['channels'][0]['total']['value']-raw[rate])<1e-7
        print('PASS shared archive interval, matching totals and saved matrix pair',flush=True)
        assert len(matrix['intervals'])==4 and len(matrix['groups'])==1
        amounts=[r['channels'][0]['total']['value'] for r in matrix['rows']]
        assert all(v>0 for v in amounts) and abs(sum(amounts)-matrix['overall']['values'][0])<1e-8
        assert matrix['groups'][0]['values']==matrix['overall']['values']
        assert all(0<r['channels'][0]['total']['coverage']<1 for r in matrix['rows'])
        import base64,hashlib
        from openpyxl import load_workbook
        files={k:base64.b64decode(v['base64'],validate=True) for k,v in matrix['files'].items()}
        assert set(files)=={'xlsx','pdf'} and files['pdf'].startswith(b'%PDF-')
        for k,raw in files.items():
            assert len(raw)==matrix['files'][k]['size'] and hashlib.sha256(raw).hexdigest()==matrix['files'][k]['sha256']
        book=load_workbook(io.BytesIO(files['xlsx']))
        assert len(book.worksheets)==2 and abs(book.worksheets[0]['B8'].value-sum(amounts))<1e-8
        assert abs(book.worksheets[1]['C9'].value-sum(amounts))<1e-8
        print('PASS XLSX and PDF same response, totals and digests',len(files['xlsx']),len(files['pdf']),flush=True)
        print('PASS grouped flow preview',amounts,'coverage marked partial',matrix['overall']['partial'],flush=True)
        print('PASS periodic preview',len(rows),'rows, starts',starts,'hourly rate total',amount,flush=True)
        args_fb=dict(reference='Interlock',feedback='Fault',seconds=25,max_gap_ms=6500)
        pair=dict(tags=['Interlock','Fault'],seconds=25,max_gap_ms=6500)
        modes=await call('runtime_state_summary',**pair)
        assert modes['covered_ms']+modes['unknown_ms']==25000 and modes['covered_ms']>=7000
        assert all(x>0 for x in modes['by_active_count_ms'])
        assert len(modes['states'])==4 and modes['simultaneous_ms']==modes['all_on_ms']
        again=await call('runtime_state_summary',**pair,end_ms=modes['end_ms'])
        assert modes['states']==again['states'] and modes['tags']==again['tags']
        absent=await call('runtime_state_summary',**dict(pair,tags=['Fault','Frozen']),end_ms=modes['end_ms'])
        assert absent['unknown_ms']==25000 and absent['all_off_ms'] is None
        print('PASS four joint BOOL states and unavailable signal',modes['by_active_count_ms'],modes['unknown_ms'],flush=True)
        timing=await call('runtime_feedback_review',**args_fb,timeout_ms=3000)
        print('Feedback edges',timing.get('counts'),timing.get('longest_observed_ms'),flush=True)
        seen=[e for e in timing['events'] if e['outcome']=='within_timeout']
        assert {e['target'] for e in seen}=={True,False} and all(2300<=e['delay_ms']<=2700 for e in seen)
        late=await call('runtime_feedback_review',**args_fb,timeout_ms=2000)
        assert late['counts'].get('late',0)>=2
        await call('runtime_feedback_review',reference='Raw',feedback='Fault',error='two distinct approved BOOL')
        print('PASS both directions, late response and numeric type refused',flush=True)
        counter=dict(tag='Raw',seconds=20,max_gap_ms=2000)
        growth=await call('runtime_counter_review',**counter)
        assert growth['excluded'].get('decrease',0)>=1 and growth['accepted_increase']>0
        wrap=await call('runtime_counter_review',**counter,modulus=10000,max_rate_per_second=1250)
        assert wrap['excluded'].get('possible_rollover',0)>=1 and not wrap['complete']
        limited=await call('runtime_counter_review',**counter,max_rate_per_second=100)
        assert limited['excluded'].get('rate_exceeded',0)>=1 and limited['accepted_increase'] is None
        print('PASS archived counter intervals',wrap['accepted_intervals'],wrap['excluded'],limited['excluded'],flush=True)
        alignment=await call('runtime_archive_compare',tags=chosen,seconds=3)
        print('Exact time alignment', {k:x['counts'] for k,x in alignment.get('tags',{}).items()},flush=True)
        assert alignment['connection']=='connected',alignment
        for key in ['Level','Raw']:
            x=alignment['tags'][key]
            assert x['exact_pairs'] and sum(x['counts'].values())==x['live_samples']
            assert all(item['state'].startswith('equal') and item['archived']==item['live'] for item in x['examples'])
        assert not alignment['tags']['Frozen']['exact_pairs']
        review=await call('runtime_threshold_review',tag='Level',direction='high',threshold=600,reset=350,seconds=30)
        assert review['connection']=='connected' and review['periods'],review
        period=next(x for x in review['periods'] if x['end_reason']=='reset')
        assert period['extreme']>=600 and period['clear_ms']>period['last_ms'] and period['observed_span_ms']>0
        print('PASS observed high period',period,flush=True)
        await call('runtime_threshold_review',tag='Fault',direction='low',threshold=0,reset=1,error='numeric alias')
        stats=await call('runtime_task_statistics',seconds=1)
        print('Task statistics',stats,flush=True)
        assert stats['connection']=='connected' and any(x['observation']=='advancing' for x in stats['tasks'])
        limits=await call('runtime_scale_read',tags=['Level','Raw'],seconds=1)
        assert limits['connection']=='connected',limits
        for k,row in limits['tags'].items():
            assert row['last']['timestamp_origin']=='unverified' and len(row['scale'])+len(row['unobserved'])==8
            print('Scale',k,sorted(row['scale']),row['last']['status_encoding'],flush=True)
        q=await call('runtime_quality_review',tags=['ScanNo','Frozen'],seconds=2,stale_ms=450)
        hot,cold=(q['tags'][k] for k in ['ScanNo','Frozen'])
        assert hot['reviewed']>1 and cold['reviewed']>=1 and cold['last']['freshness']=='stale'
        for row in (hot,cold):
            assert row['effective']['good']==row['reviewed'] and row['transitions']==0,row
            assert row['encoding']['implicit_zero']==row['raw']['unknown'],row
        print('Quality review',hot['encoding'],cold['encoding'],flush=True)
        stale_range=(await call('runtime_archive_range',**span))['next_cursor']
        stale=(await call('runtime_history_page',**args))['next_cursor']
        stale_table=(await call('runtime_trend_table',**table_args))['next_cursor']
        print('Shutdown',await asyncio.wrap_future(work),flush=True)
        assert (await call('runtime_archive_range',**span,cursor=stale_range))=={'connection':'disconnected'}
        assert (await call('runtime_trend_table',**table_args,cursor=stale_table))=={'connection':'disconnected'}
        assert (await call('runtime_status'))['connection']=='disconnected'
        assert (await call('runtime_quality_review',tags=['Level']))=={'connection':'disconnected'}
        assert (await call('runtime_read',tags=['Level']))=={'connection':'disconnected'}
        assert (await call('runtime_task_statistics'))=={'connection':'disconnected'}
        assert (await call('runtime_trend_compare',**relation))=={'connection':'disconnected'}
        assert (await call('runtime_archive_compare',tags=['Level']))=={'connection':'disconnected'}
        await call('runtime_history_page',**args,cursor=stale,error='expired cursor')
        print('PASS same stdio session detected stopped Runtime, no cached values')

if __name__=='__main__':main()
