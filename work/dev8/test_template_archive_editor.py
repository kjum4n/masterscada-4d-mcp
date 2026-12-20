import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
async def observe_archive(source,counter,devices,batch,control,raw_signal,origins,fragment=None):
    if os.getenv('MS4D_TRUSTED_TEST_HOST')!='1':raise RuntimeError('Trusted host opt-in required')
    from concurrent.futures import ThreadPoolExecutor
    import runtime_online as api
    with s.stage_from(source,s.digest(source)) as runtime:
        folder=ms.design.n.st.build(s,runtime)
        outputs=[[counter['id'],'ScanNo',counter['type']],[control['id'],'Level',control['type']],[raw_signal['id'],'Raw',raw_signal['type']]]
        for obj in devices:
            for field in obj['parameters']:
                outputs.append([field['id'],obj['name']+field['name'],field['type']])
        aliases={k:[i,t] for i,k,t in outputs}
        locations={o['name']+f['name']:[o['id'],f['name']] for o in devices for f in o['parameters']}
        if fragment is not None:
            assert locations==fragment['instance_archives']
            assert all(aliases[k]==v for k,v in fragment['tags'].items())
            locations=fragment['instance_archives']
        version=json.loads((folder/'cfg/ProjInfo.json').read_bytes())['VersionEditsInfo']['ProjectVersion']
        os.environ['MS4D_DIAGNOSTIC_PROFILE']=json.dumps(dict(url=api.URL,project_id=s.DEMO_GUID,
            version=str(version),tags=aliases,instance_archives=locations))
        async with client.connect(profile='runtime') as (_,call):
            with ThreadPoolExecutor(max_workers=1) as worker:
                work=worker.submit(ms.design.n.demo_bench.run,s,folder,outputs,{'finish':[0,300]}, {},
                                   judge=lambda rows:dict(samples=len(rows)),diagnostics=True)
                trace=folder/'bench/trace.jsonl'
                while not trace.exists() or trace.stat().st_size<40:
                    if work.done():raise RuntimeError(work.result())
                    await asyncio.sleep(.1)
                await asyncio.sleep(12)
                online=await call('runtime_read',tags=list(aliases)[1:])
                samples={k:v['samples'][-1] for k,v in online['tags'].items()}
                print('Runtime values',[(v['value'],v['quality'],bool(v['source_ms'])) for v in samples.values()],flush=True)
                assert all(v['source_ms'] and v['value'] is not None for v in samples.values())
                assert samples['PumpAPressure']['value']>18 and samples['PumpBPressure']['value']>18
                checked=await call('runtime_archive_check',**batch,seconds=30,min_good=2,include_receipt=origins is not None)
                print('Archive verification',[(r['index_state'],r.get('unique_good'),r['issues']) for r in checked['checks']],flush=True)
                if origins is None:
                    assert checked['passed'] and len(checked['checks'])==1 and checked['checks'][0]['alias']=='Level'
                    table=await call('runtime_trend_table',**checked['trend_table_arguments'])
                    count=table['pens']['Level']['records']
                    assert count==checked['checks'][0]['records'] and count>=2
                    stopped=work.result()
                    assert stopped['stopped'] and stopped['imitation'] and not stopped['tag_writes']
                    assert (await call('runtime_status'))['connection']=='disconnected'
                    print('PASS rewired report input archive and exact trend, Runtime stopped',count,flush=True)
                    return
                assert len(checked['checks'])==4
                links=[]
                for group in origins['path_batches']:
                    proof=await call('runtime_archive_paths',**group,seconds=30,min_good=2,end_ms=checked['end_ms'])
                    assert proof['start_ms']==checked['start_ms'] and proof['end_ms']==checked['end_ms']
                    links.extend(proof['paths'])
                assert len(links)==4
                assert {r['id']:r['passed'] for r in checked['checks']}=={r['signal']:r['signal_passed'] for r in links}
                level=next(r for r in links if r['provider_alias']=='Level')
                assert level['signal_alias']=='PumpBFlowRate' and level['provider_passed']
                print('PASS linked archive diagnostics',[(r['signal_alias'],r['confirmed']) for r in links],flush=True)
                assert checked['passed'] and level['confirmed']=='both'
                view=await call('runtime_trend_table',**checked['trend_table_arguments'])
                assert all(view['pens'][r['alias']]['records']==r['records'] for r in checked['checks'])
                index=await call('runtime_archive_catalog',tags=list(locations))
                histories={}
                for alias,pair in locations.items():
                    item=index['tags'][alias]
                    assert item['state']=='indexed' and [item['instance_id'],item['field_path']]==pair
                    samples=(await call('runtime_history',tag=alias,seconds=30))['samples']
                    histories[alias]=[v['value'] for v in samples if v['quality']=='good']
                    assert len(set(histories[alias]))>=3
                assert max(histories['PumpAFlowRate'])>max(histories['PumpBFlowRate'])
                print('PASS independent instance archives and four matching trend counts',
                      [r['records'] for r in checked['checks']],flush=True)
                window=dict(start_ms=checked['start_ms'],end_ms=checked['end_ms'],min_good=2)
                receipt=checked['receipt']
                counts={r['alias']:r['records'] for r in checked['checks']}
                baseline=dict(expected=[dict(id=control['id'],type=control['type'])])
                checked=await call('runtime_archive_check',**baseline,seconds=30,min_good=2,end_ms=checked['end_ms'])
                assert checked['passed']
                params=checked['trend_table_arguments']
                table=await call('runtime_trend_table',**params)
                assert table['end_ms']==checked['end_ms'] and table['start_ms']==checked['start_ms']
                assert all(table['pens'][r['alias']]['records']==r['records'] for r in checked['checks'])
                again=await call('runtime_archive_check',**baseline,seconds=30,min_good=2,end_ms=checked['end_ms'])
                assert again['checks']==checked['checks']
                print('PASS direct control signal, fixed trend and archive counts',table['pens']['Level']['records'],flush=True)
                stopped=work.result()
                assert stopped['stopped'] and stopped['imitation'] and not stopped['tag_writes']
                assert (await call('runtime_status'))['connection']=='disconnected'
                def verify_stored(db):
                    for alias,(owner,path) in locations.items():
                        rows=db.execute("""select d.value from items i join data_raw d on i.id=d.archive_itemid
                            where i.itemid=? and i.path=? and d.status_code=0 and d.layer=0
                            order by d.source_time limit 500""",(owner,path)).fetchall()
                        data=[row[0] for row in rows]
                        assert data[:len(histories[alias])]==histories[alias]
                    return dict(verified=True)
                assert ms.design.p.archive_read(s.local(folder/'bench'/'data.db'),verify_stored)['verified']
                archives=source.parents[2]/'archives'
                archives.mkdir(exist_ok=True)
                shutil.copyfile(s.local(folder/'bench'/'data.db'),archives/'station.db')
                print('PASS closed database matches all four live history prefixes, stopped without tag writes',flush=True)
                return window,counts,receipt

async def run(rev,archive,lab,signals):
    counter=signals['ScanNo']
    from datetime import datetime
    async with client.connect(profile='objects') as (_,call):
        batch=dict(name='MeterUnit',owner='Station',parameters=[
            dict(name='FlowRate',type='REAL',value=2.5),dict(name='Pressure',type='INT',value=10)],
            equipment=[dict(name='PumpA'),dict(name='PumpB',values=dict(Pressure=18))])
        plan=await call('native_object_plan',expected_revision=rev,batch=batch)
        installed=await call('native_object_apply',expected_revision=rev,batch=batch,plan_id=plan['plan_id'])
    base=installed['revision']
    parent=base
    template_id=installed['template']['id']
    ids=[x['id'] for x in installed['template']['parameters']]
    async with client.connect(profile='objects') as (_,call):
        query=dict(expected_revision=base,template_id=template_id)
        read=await call('native_template_archives',**query,ids=ids)
        def settings(result):return result['parameters']+result['instance_parameters']
        assert len(settings(read))==6
        print('PASS read six fields',[(p['enabled'],bool(p['template'])) for p in settings(read)],flush=True)
        def targets(result):return [dict(id=x['id'],expected_enabled=x['enabled'],expected_template=x['template'],
                                          enabled=True,template=archive) for x in result['parameters']]
        edit=dict(**query,targets=targets(read))
        preview=await call('native_template_archive_plan',**edit)
        assert not preview['saved'] and preview['changes']
        await call('native_template_archive_apply',**edit,plan_id='incorrect',error='plan mismatch')
        written=await call('native_template_archive_apply',**edit,plan_id=preview['plan_id'])
        assert written['saved'] and written['changes']==preview['changes']
        base=written['revision']
        query.update(expected_revision=base)
        opened=await call('native_template_archives',**query,ids=ids)
        assert settings(opened)==settings(written) and all(x['enabled'] and x['template']==archive for x in settings(opened))
        again=await call('native_template_archive_plan',**query,targets=targets(opened))
        assert not again['changes'] and not again['saved']
        print('PASS six archive settings inherited after reopen, unchanged second plan',flush=True)
        archived=base
        feeds=[]
        for obj in installed['instances']:
            for field in obj['parameters']:
                name='ScanNo' if field['type']=='INT' else ('Raw' if obj['name']=='PumpA' else 'Level')
                feeds.append(dict(source=signals[name]['id'],target=field['id']))
        link=dict(expected_revision=base,template_id=template_id,feeds=feeds)
        field_ids={x['name']:x['id'] for x in installed['template']['parameters']}
        sources={x['target']:x['source'] for x in feeds}
        expect=[dict(instance=obj['id'],parameter=field_ids[f['name']],source=sources[f['id']])
                for obj in installed['instances'] for f in obj['parameters']]
        async def review(version,items=expect):
            return await call('native_instance_link_review',expected_revision=version,template_id=template_id,expected=items)
        assert (await review(base))['counts']=={'missing':4}
        assert (await review(base,[dict(x,source=None) for x in expect]))['passed']
        proposal=await call('native_instance_link_plan',**link)
        assert proposal['verified'] and not proposal['saved'] and proposal['added']==4
        saved=await call('native_instance_link_apply',**link,plan_id=proposal['plan_id'])
        assert saved['saved'] and saved['links']==proposal['links']
        base=saved['revision']
        link.update(expected_revision=base)
        assert (await call('native_instance_link_plan',**link))['added']==0
        linked=await call('native_object_library',expected_revision=base,template_id=template_id)
        devices=linked['instances']
        assert {x['id']:x['sources'] for obj in devices for x in obj['parameters']}=={r['target']:[r['source']] for r in feeds}
        result=await review(base)
        assert result['passed'] and result['counts']=={'matched':4}
        assert len(result['shared_sources'])==1 and result['shared_sources'][0]['expected']
        swap={signals['Level']['id']:signals['Raw']['id'],signals['Raw']['id']:signals['Level']['id']}
        crossed=await review(base,[dict(x,source=swap.get(x['source'],x['source'])) for x in expect])
        assert crossed['counts']=={'matched':2,'mismatch':2} and len(crossed['crossed_pairs'])==1
        print('PASS four feeds, shared counter and simulated pair inversion on reopened model',flush=True)
        print('PASS local template inputs, four links after reopen, repeated plan',flush=True)
    measures=[dict(label='Volume',unit='m3',op='flow',method='linear',per='hour',max_gap_seconds=60),
              dict(label='Pressure',unit='bar',op='mean')]
    rows=[]
    for item in devices:
        fields={p['name']:p['id'] for p in item['parameters']}
        rows.append(dict(group='Line',name=item['name'],ids=[fields[k] for k in ('FlowRate','Pressure')]))
    table=dict(name='PumpDaily',title='Daily totals',measures=measures,rows=rows)
    zone=int(datetime.now().astimezone().utcoffset().total_seconds()//60)
    form=dict(table=table,period=dict(kind='day',date='2024-01-01',offset_minutes=zone))
    args=dict(form=form,anchor=devices[0]['parent'],expected_revision=base,source_mode='object_signals')
    async with client.connect(profile='reports') as (_,call):
        proposal=await call('native_matrix_plan',**args)
        assert proposal['verified'] and proposal['action']=='create' and not proposal['saved']
        print('PASS direct matrix SDK preview, archive states',[r['archiving'] for r in proposal['sources']],flush=True)
        await call('native_matrix_apply',**dict(args,source_mode='archive_columns'),plan_id=proposal['plan_id'],error='plan mismatch')
        saved=await call('native_matrix_apply',**args,plan_id=proposal['plan_id'])
        assert saved['saved'] and saved['verified'] and saved['parameters']==[k for row in rows for k in row['ids']]
        assert [r['owner'] for r in saved['sources']]==[r['id'] for r in devices for _ in measures]
        assert saved['archiving_configured'] and all(x['archiving'] for x in saved['sources'])
        child=saved['revision']
        args.update(expected_revision=child)
        opened=await call('native_matrix_read',**args)
        assert opened['sources']==saved['sources'] and opened['action']=='unchanged'
        unchanged=await call('native_matrix_apply',**args,plan_id=opened['plan_id'])
        assert not unchanged['saved'] and unchanged['revision']==child
        expected=[dict(column=r['column'],signal=r['id'],**(dict(op='flow',method='linear',per='hour')
                    if r['name']=='FlowRate' else dict(op='mean'))) for r in opened['sources']]
        audit=await call('native_report_processing_check',expected_revision=child,report=opened['report'],expected=expected)
        assert audit['passed'],audit
        print('PASS original parameter IDs, four bindings, two integrals, two means, no-op',flush=True)
        coverage=await call('native_archive_coverage',expected_revision=child,reports=[opened['report']],trace_sources=True)
        print('Archive consumers',coverage['counts'],flush=True)
        assert coverage['all_inputs_planned'] and len(coverage['runtime_batches'])==1
        batch=coverage['runtime_batches'][0]
        assert sorted(saved['parameters'])==[r['id'] for r in batch['expected']]
        origins=coverage['origins']
        assert [len(group['paths']) for group in origins['path_batches']]==[3,1]
        assert {r['signal']:r['provider'] for r in origins['paths']}=={f['target']:f['source'] for f in feeds}
        assert len(origins['providers'])==3
        print('PASS three distinct providers behind four report inputs',flush=True)
        if '--provider' in sys.argv:
            provider=signals['Level']['id']
            signal=next(x['signal'] for x in origins['paths'] if x['provider']==provider)
            use=next(x for x in coverage['consumers'] if x['signal']==signal)
            move=dict(source=use['source'],column=use['column'],signal=provider,current_signal=signal)
            select=dict(report=opened['report'],expected_revision=child,moves=[move])
            await call('native_report_rewire_plan',**select,error='permutation')
            proposal=await call('native_report_rewire_plan',**select,mode='direct_provider')
            assert not proposal['saved'] and proposal['changed_count']==1
            await call('native_report_rewire_apply',**select,plan_id=proposal['plan_id'],error='plan mismatch')
            result=await call('native_report_rewire_apply',**select,mode='direct_provider',plan_id=proposal['plan_id'])
            assert result['saved'] and result['changed_count']==1
            fixed=result['revision']
            after=await call('native_archive_coverage',expected_revision=fixed,reports=[opened['report']])
            assert sorted(x['signal'] for x in after['consumers'])==sorted(provider if v==signal else v for v in saved['parameters'])
            adjusted=[dict(row,signal=provider) if row['signal']==signal else row for row in expected]
            checks=await call('native_report_processing_check',expected_revision=fixed,report=opened['report'],expected=adjusted)
            assert checks['passed'],checks
            assert next(row for row in adjusted if row['signal']==provider)['op']=='flow'
            print('PASS direct input change persisted, original aggregates, divisor, other columns',flush=True)
            if '--runtime' in sys.argv:
                target=next(r for r in after['runtime_batches'][0]['expected'] if r['id']==provider)
                await observe_archive(lab/'native'/fixed/'Examples',counter,devices,dict(expected=[target]),signals['Level'],signals['Raw'],None)
            undo=dict(expected_revision=fixed,target_revision=child)
            token=await call('native_restore_plan',**undo)
            assert (await call('native_restore_apply',**undo,plan_id=token['plan_id']))['switched']
            restored=await call('native_report_processing_check',expected_revision=child,report=opened['report'],expected=expected)
            assert restored['passed']
            print('PASS original report bindings restored',flush=True)
        elif '--runtime' in sys.argv:
            query=dict(expected_revision=child,template_id=template_id,ids=ids,instances=[o['id'] for o in devices])
            mapping=await call('native_instance_archive_map',**query)
            assert mapping['all_selected'] and not mapping['checked_catalog']
            assert sorted(x['id'] for x in mapping['runtime_batches'][0]['expected'])==sorted(saved['parameters'])
            print('PASS prepared profile for four report inputs',flush=True)
            window,counts,receipt=await observe_archive(lab/'native'/child/'Examples',counter,devices,batch,signals['Level'],signals['Raw'],
                                  origins,mapping['profile_fragment'])
            matched=await call('native_instance_archive_map',**query,archive='station',audit=window)
            proof=await call('archive_instance_verify',archive='station',archive_sha256=matched['archive_sha256'],receipt=receipt)
            print('Closed vs Runtime values and times',[(x['alias'],x.get('records'),x['issues']) for x in proof['checks']],flush=True)
            assert proof['passed'] and len(proof['checks'])==4
            actual={r['alias']:r['evidence']['unique_good'] for r in matched['bindings']}
            assert matched['passed'] and actual==counts,(matched['bindings'],counts)
            print('PASS closed vs Runtime counts by alias',actual,flush=True)
            async with client.connect(profile='archives') as (_,search):
                for path in ('FlowRate','Pressure'):
                    q=dict(archive='station',archive_sha256=matched['archive_sha256'],text=path.lower(),
                           field_path=path,kind='field',owner_ids=[x['id'] for x in devices],limit=1)
                    page=await search('archive_find',**q)
                    assert page['matched']==page['matched_owners']==2 and page['next_cursor']
                    last=await search('archive_find',**q,cursor=page['next_cursor'])
                    assert last['next_cursor'] is None
                    found=page['items']+last['items']
                    assert {x['parameter'] for x in found}==set(q['owner_ids'])
                    assert all(x['address_matches']==1 and x['field_path']==path for x in found)
                    assert {x['archive_id'] for x in found}=={x['archive_id'] for x in proof['checks'] if x['field']==path}
                    print('PASS two owners, paged exact field matches prior Runtime receipt',path,flush=True)
                keys={r['alias']:r['archive_id'] for r in proof['checks']}
                ref=mapping['profile_fragment']
                async def preflight(fragment,reference=ref):
                    return await search('archive_instance_preflight',archive='station',archive_sha256=matched['archive_sha256'],
                                        fragment=fragment,reference=reference)
                correct=await preflight(ref)
                assert correct['passed'] and {r['alias']:r['archive_id'] for r in correct['checks']}==keys
                locations=dict(ref['instance_archives'])
                one,two='PumpAFlowRate','PumpBFlowRate'
                locations[one],locations[two]=locations[two],locations[one]
                swapped=dict(ref,instance_archives=locations)
                assert (await preflight(swapped,None))['passed']
                moved=await preflight(swapped)
                assert not moved['passed'] and [r['alias'] for r in moved['checks'] if 'location_changed' in r['issues']]==[one,two]
                wrong=dict(ref['instance_archives'])
                wrong[one]=[ref['tags'][one][0],wrong[one][1]]
                report=await preflight(dict(ref,instance_archives=wrong))
                assert any('owner_is_live_id' in r['issues'] and 'missing_field' in r['issues'] for r in report['checks'])
                print('PASS four closed addresses, swapped owners and live ID used as owner',flush=True)
                for path in ('Pressure','FlowRate'):
                    pair=await search('archive_pair_review',archive='station',archive_sha256=matched['archive_sha256'],
                                      reference=keys['PumpA'+path],measured=keys['PumpB'+path],audit=window)
                    print('Closed pair',path,pair['state'],pair['pairs'],pair['outside'],pair['issues'],flush=True)
                    assert pair['pairs']>=3 and pair['pairs']==pair['exact_time_pairs']
                    if path=='Pressure':assert pair['passed'] and pair['mean_absolute_error']==0
                    else:assert pair['state']=='different' and pair['worst']['delta']!=0
            strict=await call('native_instance_archive_map',**query,archive='station',audit=dict(window,max_gap_ms=100))
            assert not strict['passed'] and all('gap_over_limit' in r['evidence']['issues'] for r in strict['bindings'])
            assert matched['checked_catalog'] and matched['profile_fragment']==mapping['profile_fragment']
            assert matched['all_selected'] and len({x['archive_id'] for x in matched['bindings']})==4
            print('PASS four unique archive keys confirmed using a closed copy',flush=True)
            check=await call('native_archive_coverage',expected_revision=child,reports=[opened['report']],
                             trace_sources=True,snapshot=dict(archive='station',archive_sha256=matched['archive_sha256'],audit=window))
            report_proof=check['snapshot']
            consumers=[r for r in report_proof['signals'] if r['consumer']]
            providers=[r for r in report_proof['signals'] if r['provider']]
            assert report_proof['passed'] and len(consumers)==4 and len(providers)==3,report_proof
            assert {r['archive_id'] for r in consumers}=={x['archive_id'] for x in matched['bindings']}
            assert all(r['observed']=='passed' for r in check['consumers'])
            assert any(r['passed'] and r['signal']==signals['Level']['id'] for r in providers),providers
            print('PASS report inputs and separate providers',len(consumers),[r['state'] for r in providers],flush=True)
        undo=dict(expected_revision=child,target_revision=base)
        token=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=token['plan_id']))['switched']
    async with client.connect(profile='objects') as (_,call):
        before=await call('native_object_library',expected_revision=base,template_id=installed['template']['id'])
        assert before['instances']==devices
        print('PASS restored station and parameters',flush=True)
        undo=dict(expected_revision=base,target_revision=archived)
        token=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=token['plan_id']))['switched']
        old=await call('native_object_library',expected_revision=archived,template_id=template_id)
        assert old['instances']==installed['instances']
        assert (await review(archived))['counts']=={'missing':4}
        print('PASS all four feeds missing again after rollback',flush=True)
        undo=dict(expected_revision=archived,target_revision=parent)
        token=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=token['plan_id']))['switched']
        original=await call('native_template_archives',expected_revision=parent,template_id=template_id,ids=ids)
        assert settings(original)==settings(read)
        print('PASS restored all archive flags and references',flush=True)
from test_pen_editor import request
req=request()
# Set a short archive interval for the changing simulation signals.
items=next(x for x in req['steps'] if x['op']=='design_test')['design']['items']
next(x for x in items if x['kind']=='archive')['fields'].update(min_ms=500,max_ms=2000,on_change=True)
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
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
            archive=next(x['id'] for x in verified['results'][4] if x['kind']=='archive')
            signals={x['name']:x for x in verified['results'][1]['parameters']}
            asyncio.run(run(rev,archive,lab,signals))
