import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
from test_pen_editor import request
async def run(rev,ids,template,screen,trend,lab,outputs):
    origin=rev
    original_template=template
    async with client.connect(profile='design') as (_,call):
        if '--preset' in sys.argv:
            preset=dict(name='Bench readings',deadband=0.25,percent=False,min_ms=500,max_ms=2000,
                        on_change=True,on_shutdown=True,all_samples=False)
            if '--changes' in sys.argv:preset.update(max_ms=0)
            options=dict(expected_revision=rev,preset=preset)
            preview=await call('native_archive_template_plan',**options)
            assert preview['action']=='create' and not preview['saved']
            await call('native_archive_template_apply',**options,plan_id='incorrect',error='plan mismatch')
            saved=await call('native_archive_template_apply',**options,plan_id=preview['plan_id'])
            assert saved['saved'] and saved['verified']
            assert saved['periodic_enabled']==('--changes' not in sys.argv)
            assert saved['change_only']==('--changes' in sys.argv)
            rev=saved['revision']
            template=saved['template']['id']
            assert template!=original_template and not saved['template']['archive_users']
            options.update(expected_revision=rev)
            identical=await call('native_archive_template_plan',**options)
            assert identical['action']=='unchanged' and identical['template']==saved['template']
            await call('native_archive_template_plan',expected_revision=rev,preset=dict(preset,deadband=2),
                       error='configuration differs')
            journal=await call('native_design_journal',expected_revision=rev)
            assert journal['entries'][0]['fields']=={'archive':{'create':1}}
            print('PASS local archive template, reopen, no-op, conflict, journal',flush=True)
        async def read(version):
            return (await call('native_signal_archives',expected_revision=version,ids=ids))['signals']
        async def coverage(version):
            return await call('native_archive_coverage',expected_revision=version,screens=[screen])
        original=await coverage(rev)
        assert original['counts']==dict(disabled=3),original
        assert not original['runtime_batches'] and not original['all_inputs_planned']
        old=await read(rev)
        print('Initial',[(x['name'],x['enabled'],x['template_name']) for x in old],flush=True)
        assert old[0]['enabled'] and old[0]['template']==original_template
        assert all(not x['enabled'] for x in old[1:])
        def target(x,enable):
            return dict(id=x['id'],enabled=enable,expected_enabled=x['enabled'],expected_template=x['template'],
                **(dict(template=template) if enable else {}))
        targets=[target(x,True) for x in old[1:]]
        args=dict(expected_revision=rev,targets=targets)
        plan=await call('native_signal_archive_plan',**args)
        assert len(plan['changes'])>=2 and not plan['saved']
        print('Verified edit',plan['changes'],flush=True)
        await call('native_signal_archive_apply',**args,plan_id='0'*64,error='plan mismatch')
        saved=await call('native_signal_archive_apply',**args,plan_id=plan['plan_id'])
        assert saved['saved']
        updated=saved['revision']
        rows=await read(updated)
        uses=await coverage(updated)
        assert uses['counts']==dict(configured=1,disabled=2) and ids[2] not in uses['disabled_ids'],uses
        assert not uses['all_inputs_planned'] and uses['runtime_batches']==[dict(expected=[dict(id=ids[2],type=rows[2]['type'])])]
        diagnostic=await call('native_trend_review',expected_revision=updated,screen=screen,trend=trend)
        assert not diagnostic['all_inputs_planned'] and diagnostic['runtime_batches']==uses['runtime_batches']
        assert [x['signal'] for x in diagnostic['pen_inputs']]==[ids[2]]
        assert [x['reason'] for x in diagnostic['skipped_pens']]==['disabled','disabled']
        print('PASS pen to archive batch and two disabled inputs',flush=True)
        print('PASS trend coverage before and after',original['counts'],uses['counts'],flush=True)
        assert rows[0]==old[0] and all(x['enabled'] and x['template']==template for x in rows[1:])
        assert [x['tracked_links'] for x in rows]==[x['tracked_links'] for x in old]
        noop=await call('native_signal_archive_plan',expected_revision=updated,targets=[target(x,True) for x in rows[1:]])
        assert not noop['changes']
        journal=await call('native_design_journal',expected_revision=updated)
        assert journal['entries'][0]['recorded']
        off=await call('native_signal_archive_plan',expected_revision=updated,targets=[target(rows[1],False)])
        assert off['signals'][0]['template']==template and not off['signals'][0]['enabled']
        if '--runtime' in sys.argv:
            if os.getenv('MS4D_TRUSTED_TEST_HOST')!='1':raise RuntimeError('Trusted host opt-in required')
            import native_design as design
            source=lab/'native'/updated/'Examples'
            with s.stage_from(source,s.digest(source)) as runtime:
                assembled=design.n.st.build(s,runtime)
                window,total=await check_runtime(assembled,outputs,diagnostic['runtime_batches'][0])
                (lab/'archives').mkdir(exist_ok=True)
                shutil.copyfile(s.local(assembled/'bench/data.db'),lab/'archives/pens.db')
            async with client.connect(profile='review') as (_,review):
                meta=await review('archive_items',archive='pens')
                proof=await review('native_archive_coverage',expected_revision=updated,screens=[screen],
                    snapshot=dict(archive='pens',archive_sha256=meta['archive_sha256'],audit=window))
                rows=proof['snapshot']['signals']
                assert not proof['snapshot']['passed'] and [r['state'] for r in rows].count('disabled')==2
                field=next(r for r in rows if r['signal']==ids[2])
                assert field['passed'] and field['evidence']['unique_good']==total,field
                from datetime import datetime,timezone,timedelta
                start=datetime.fromtimestamp(window['start_ms']/1000,timezone.utc)-timedelta(minutes=5)
                channel=next(x for x in meta['items'] if x['parameter']==ids[2])
                period=dict(kind='shift',date=start.date().isoformat(),start=start.strftime('%H:%M'),hours=1,offset_minutes=0)
                report=await review('archive_duty_report',archive='pens',archive_sha256=meta['archive_sha256'],period=period,
                                    channels=[dict(archive_id=channel['archive_id'],label='Fault',max_gap_ms=30000,short_ms=30000)])
                saved_trend=await review('native_trend_review',expected_revision=updated,screen=screen,trend=trend,
                    snapshot=dict(archive='pens',archive_sha256=meta['archive_sha256'],audit=window))
                history=saved_trend['history']
                assert not history['all_archives_passed'] and len(history['series'])==1
                assert [r['state'] for r in history['pens']].count('disabled')==2
                active=next(x for x in history['pens'] if x['passed'])
                assert active['archive_id']==channel['archive_id'] and active['unique_good']==total
                assert active['minimum']['value']==0 and active['maximum']['value']==1
                print('PASS saved trend history, two disabled pens, one binary range',active['axis'],flush=True)
                rate_key=next(x['archive_id'] for x in meta['items'] if x['parameter']==ids[0])
                # Use the synthetic ramp as a rate to exercise asynchronous recording, not as an engineering unit conversion.
                async with client.connect(profile='archives') as (_,inspect):
                    result=await inspect('archive_flow_split',archive='pens',archive_sha256=meta['archive_sha256'],period=period,
                        pairs=[dict(label='Synthetic ramp',unit='u',rate_id=rate_key,state_id=channel['archive_id'],
                                    max_rate_gap_ms=3000,max_state_gap_ms=30000,method='linear',per='second')])
                split=result['pairs'][0]
                parts=split['by_state']
                assert not result['complete'] and split['rate_unknown_ms']>0 and split['state_unknown_ms']>0
                assert all(parts[k]['amount']>0 for k in ('active','inactive'))
                assert abs(split['observed_amount']-sum(v['amount'] or 0 for v in parts.values()))<1e-6
                print('PASS integral of synthetic ramp by Fault state',parts,flush=True)
                row=report['channels'][0]
                print('Duty on stopped copy',row,flush=True)
                assert row['active_ms']>0 and row['completed']>=1 and row['short_cycles']>=1 and row['unknown_ms']>0
                assert row['context']['non_binary']==0 and row['starts']>=1 and row['stops']>=1
                print('PASS closed screen pen counts, two disabled sources',total,flush=True)
        restore=dict(expected_revision=updated,target_revision=rev)
        undo=await call('native_restore_plan',**restore)
        assert (await call('native_restore_apply',**restore,plan_id=undo['plan_id']))['switched']
        assert await read(rev)==old
        print('PASS archive assignment, flag, reopen, journal, no-op and restore',flush=True)
        if origin!=rev:
            restore=dict(expected_revision=rev,target_revision=origin)
            undo=await call('native_restore_plan',**restore)
            assert (await call('native_restore_apply',**restore,plan_id=undo['plan_id']))['switched']
            assert await read(origin)==old
            print('PASS restored original template selection',flush=True)

async def check_runtime(folder,outputs,batch):
    import time
    from concurrent.futures import ThreadPoolExecutor
    import native_design as d
    import runtime_online as api
    version=json.loads((folder/'cfg/ProjInfo.json').read_bytes())['VersionEditsInfo']['ProjectVersion']
    os.environ['MS4D_DIAGNOSTIC_PROFILE']=json.dumps(dict(url=api.URL,project_id=s.DEMO_GUID,
        version=str(version),tags={name:[i,typ] for i,name,typ in outputs if name=='Fault'}))
    with ThreadPoolExecutor(max_workers=1) as executor:
        async with client.connect(profile='runtime') as (_,call):
            work=executor.submit(d.n.demo_bench.run,s,folder,outputs,{'finish':[0,200]}, {},
                judge=lambda rows:dict(scans=len(rows)),diagnostics=True)
            trace=folder/'bench/trace.jsonl'
            while not trace.exists() or trace.stat().st_size<40:
                if work.done():raise RuntimeError(work.result())
                time.sleep(.1)
            time.sleep(12)
            evidence=await call('runtime_archive_check',**batch,seconds=30,min_good=2)
            print('Trend source in saved revision',evidence.get('checks'),flush=True)
            assert evidence['passed'] and evidence['checks'][0]['alias']=='Fault'
            table=await call('runtime_trend_table',**evidence['trend_table_arguments'])
            assert set(table['pens'])=={'Fault'} and table['total']>=2
            values=[r['cells']['Fault'] for r in table['rows']]
            assert all(r['origin']=='exact' and r['usable'] for r in values)
            assert {r['value'] for r in values}=={True,False}
            if '--changes' in sys.argv:
                assert all(x['value']!=y['value'] for x,y in zip(values,values[1:])),values
                print('PASS change-only history', [x['value'] for x in values],flush=True)
            print('PASS one saved pen to exact table rows',len(values),'both BOOL states',flush=True)
            result=work.result()
            assert result['stopped'] and result['imitation'] and not result['tag_writes']
            assert (await call('runtime_archive_check',**batch))==dict(connection='disconnected')
            print('PASS offline trend input confirmed by Runtime, disconnected after shutdown')
            return dict(start_ms=evidence['start_ms'],end_ms=evidence['end_ms'],min_good=2),len(values)
async def analog_check(rev,level,screen,trend,lab,outputs):
    import time
    import native_design as design
    async with client.connect(profile='design') as (_,call):
        async def pens(version):
            return (await call('native_trend_pens',expected_revision=version,trend=trend))['items']
        old=await pens(rev)
        item=next(x for x in old if x['values']['source_id']==level)
        edit=dict(id=item['id'],fields=dict(autoscale=False,min_y=200,max_y=800))
        preview=await call('native_pen_preview',expected_revision=rev,trend=trend,edits=[edit])
        assert preview['valid'] and not preview['confirmations'],preview
        change=dict(expected_revision=rev,batch=preview['batch'])
        plan=await call('native_design_plan',**change)
        saved=await call('native_design_apply',**change,plan_id=plan['plan_id'])
        child=saved['revision']
        opened=await pens(child)
        current=next(x for x in opened if x['id']==item['id'])
        assert all(current['values'][k]==v for k,v in edit['fields'].items())
        print('PASS manual axis after reopen',edit['fields'],flush=True)
        if '--runtime' in sys.argv:
            if os.getenv('MS4D_TRUSTED_TEST_HOST')!='1':raise RuntimeError('Trusted host opt-in required')
            source=lab/'native'/child/'Examples'
            with s.stage_from(source,s.digest(source)) as runtime:
                folder=design.n.st.build(s,runtime)
                start=int(time.time()*1000)-2000
                stopped=design.n.demo_bench.run(s,folder,outputs,{'finish':[0,160]}, {},judge=lambda rows:dict(count=len(rows)))
                assert stopped['stopped'] and not stopped['tag_writes']
                (lab/'archives').mkdir(exist_ok=True)
                shutil.copyfile(s.local(folder/'bench/data.db'),lab/'archives/levels.db')
            async with client.connect(profile='review') as (_,read):
                meta=await read('archive_items',archive='levels')
                audit=dict(start_ms=start,end_ms=int(time.time()*1000)+1000,min_good=4)
                snapshot=dict(archive='levels',archive_sha256=meta['archive_sha256'],audit=audit)
                result=await read('native_trend_review',expected_revision=child,screen=screen,trend=trend,snapshot=snapshot)
                field=next(x for x in result['history']['pens'] if x['pen']==item['id'])
                print('Manual axis evidence',field,flush=True)
                assert field['outside']==['below','above'] and field['signal']==level and field['unique_good']>=4
                assert field['minimum']['value']<200 and field['maximum']['value']>800
            if '--fit' in sys.argv:
                audit.update(max_gap_ms=12000)
                options=dict(expected_revision=child,screen=screen,trend=trend,pens=[item['id']],snapshot=snapshot,
                             padding_percent=5,step=10.0)
                proposal=await call('native_pen_axis_preview',**options)
                assert proposal['valid'] and not proposal['saved'] and len(proposal['changes'])==2,proposal
                assert {x['field'] for x in proposal['changes']}=={'min_y','max_y'}
                change=dict(expected_revision=child,batch=proposal['batch'])
                plan=await call('native_design_plan',**change)
                fitted=await call('native_design_apply',**change,plan_id=plan['plan_id'])
                version=fitted['revision']
                verified=await pens(version)
                updated=next(x['values'] for x in verified if x['id']==item['id'])
                assert updated['min_y']<=field['minimum']['value']<field['maximum']['value']<=updated['max_y']
                assert [x['id'] for x in verified]==[x['id'] for x in opened]
                assert [x['values']['source_id'] for x in verified]==[x['values']['source_id'] for x in opened]
                same=await call('native_pen_axis_preview',**dict(options,expected_revision=version))
                assert same['valid'] and same['batch'] is None and same['unchanged']==options['pens']
                print('PASS archive fit, unchanged sources and second preview',updated['min_y'],updated['max_y'],flush=True)
                undo_fit=dict(expected_revision=version,target_revision=child)
                back=await call('native_restore_plan',**undo_fit)
                assert (await call('native_restore_apply',**undo_fit,plan_id=back['plan_id']))['switched']
                assert await pens(child)==opened
        restore=dict(expected_revision=child,target_revision=rev)
        undo=await call('native_restore_plan',**restore)
        assert (await call('native_restore_apply',**restore,plan_id=undo['plan_id']))['switched']
        assert await pens(rev)==old
        print('PASS original axis and pen order restored',flush=True)

analog='--analog' in sys.argv
req=request(analog)
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        params={x['name']:x['id'] for x in verified['results'][1]['parameters']}
        ids=[params[k] for k in ('Level','Raw','Fault')]
        template=next(x['id'] for x in verified['results'][4] if x['kind']=='archive')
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
            trend=next(x['id'] for x in verified['results'][4] if x['kind']=='trend')
            outputs=[[x['id'],x['name'],x['type']] for x in verified['results'][1]['parameters']]
            if analog:asyncio.run(analog_check(rev,ids[0],verified['results'][2]['id'],trend,lab,outputs))
            else:asyncio.run(run(rev,ids,template,verified['results'][2]['id'],trend,lab,outputs))
