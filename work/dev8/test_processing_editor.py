import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
import matrix
async def run(rev,info):
    async with client.connect(profile='review') as (_,call):
        signals=info['actual']['parameters']
        for key in ('actual','control'):
            result=await call('native_report_sources',expected_revision=rev,report=info[key]['report'])
            assert result['total_columns']==len(result['signals'])==len(signals) and not result['truncated']
            print(key,result['signals'][0]['settings'],flush=True)
            assert [x['id'] for x in result['signals']]==signals
            expected=[dict(column=x['column'],signal=x['id'],interval_unit='Hour',bad_as_null=True,
                           **(dict(op='flow',method='linear',per='hour') if key=='control' else dict(op='mean')))
                      for x in result['signals']]
            async def review():
                return await call('native_report_processing_check',expected_revision=rev,report=info[key]['report'],expected=expected)
            assert (await review())['passed']
            if key=='control':
                expected[0].update(per='minute',method='step')
                expected[1].update(signal=signals[0],bad_as_null=False,interval_unit='Day')
                invalid=await review()
                reasons=[set(r['issues']) for r in invalid['checks']]
                assert not invalid['passed'] and reasons==[{'wrong_divisor','wrong_integration_method'},
                    {'signal_mismatch','wrong_bad_as_null','wrong_interval_unit'},set()]
                print('PASS processing checks, inactive settings skipped, 5 discrepancies in 2 columns',flush=True)
    async with client.connect() as (_,call):
        control=info['control']['report']
        settings=[dict(column=x['column'],signal=x['id'],current_method='Trapezium',current_divisor=3600,
                       method='step',per='minute') for x in result['signals'][:2]]
        args=dict(expected_revision=rev,report=control,settings=settings)
        await call('native_report_flow_plan',**dict(args,settings=[settings[0],dict(settings[1],current_divisor=60)]),
                   error='flow settings changed')
        plan=await call('native_report_flow_plan',**args)
        assert not plan['saved'] and plan['verified'] and len(plan['changes'])==2
        print('PASS periodic flow plan on two columns',flush=True)
        await call('native_report_flow_apply',**args,plan_id='0'*64,error='flow plan mismatch')
        child=await call('native_report_flow_apply',**args,plan_id=plan['plan_id'])
        assert child['saved'] and child['changes']==plan['changes']
        changed=await call('native_report_sources',expected_revision=child['revision'],report=control)
        assert changed['signals'][2]==result['signals'][2]
        for old,new in zip(result['signals'][:2],changed['signals'][:2]):
            assert new==dict(old,settings=dict(old['settings'],integration_method='LeftRectangle',divisor=60))
        noop=[dict(x,current_divisor=60,current_method='LeftRectangle') for x in settings]
        repeated=await call('native_report_flow_plan',expected_revision=child['revision'],report=control,settings=noop)
        assert not repeated['changes']
        undo=dict(expected_revision=child['revision'],target_revision=rev)
        token=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=token['plan_id']))['switched']
        assert await call('native_report_sources',expected_revision=rev,report=control)==result
        print('PASS two periodic integrals, retained links, unchanged third column, no-op and restore',flush=True)
        return child['revision']

async def observe(folder,outputs):
    from concurrent.futures import ThreadPoolExecutor
    from math import fsum,isclose
    import time
    import runtime_online as api
    version=json.loads((folder/'cfg/ProjInfo.json').read_bytes())['VersionEditsInfo']['ProjectVersion']
    tags={name:[i,t] for i,name,t in outputs if name.startswith('Point')}
    assert set(tags)=={'Point01','Point02','Point03'}
    os.environ['MS4D_DIAGNOSTIC_PROFILE']=json.dumps(dict(url=api.URL,project_id=s.DEMO_GUID,version=str(version),tags=tags))
    with ThreadPoolExecutor(max_workers=1) as executor:
        async with client.connect(profile='runtime') as (_,call):
            work=executor.submit(matrix.n.demo_bench.run,s,folder,outputs,{'finish':[0,210]}, {},
                judge=lambda rows:dict(scans=len(rows)),diagnostics=True)
            trace=folder/'bench/trace.jsonl'
            while not trace.exists() or trace.stat().st_size<40:
                if work.done():raise RuntimeError(work.result())
                time.sleep(.1)
            time.sleep(8)
            measures=[dict(op='flow',label=name,unit='unit',method='linear' if name=='Point03' else 'step',
                       per='hour' if name=='Point03' else 'minute',max_gap_seconds=2) for name in tags]
            args=dict(equipment=[dict(name='Bench',group='Test',tags=list(tags))],measures=measures,seconds=30,interval_seconds=5)
            result=await call('runtime_matrix_preview',**args)
            assert result['connection']=='connected'
            last=result['intervals'][-1]['end_ms']
            for i,(key,channel) in enumerate(zip(tags,result['rows'][0]['channels'],strict=True),1):
                history=await call('runtime_history_page',tag=key,seconds=30,limit=500)
                assert history['next_cursor'] is None
                values=[p for p in history['samples'] if p['source_ms']<=last][:channel['records']]
                assert len(values)==channel['records']>=30
                assert all(x['quality']=='good' and x['value']==i*j for j,x in enumerate(values,1))
                span=[(b['source_ms']-a['source_ms']) for a,b in zip(values,values[1:])]
                assert all(0<dt<=2000 for dt in span)
                expected=fsum(dt*i*(j+(0.5 if i==3 else 0)) for j,dt in enumerate(span,1))/(3600000 if i==3 else 60000)
                assert isclose(channel['total']['value'],expected,rel_tol=1e-10)
                print('PASS raw ramp integral',key,len(values),'samples',round(expected,6),flush=True)
            status=work.result()
            assert status['stopped'] and status['imitation'] and not status['tag_writes']
            assert (await call('runtime_matrix_preview',**args))==dict(connection='disconnected')
            print('PASS stopped Runtime, no cached report',flush=True)

spec=dict(test_arithmetic=True,name='Totals',title='Archive comparison',start='2024-01-01T00:00:00',end='2024-01-02T00:00:00',
          kind='day',measures=[dict(label='Mean',unit='m',op='mean',method='linear',seconds=3600)],
          rows=[dict(group='Pumps',name='P'+str(i),ids=[i]) for i in (1,2,3)])
req=matrix.fixture(spec)
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        ids=verified['results'][2]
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
            child=asyncio.run(run(rev,ids))
            if '--runtime' in sys.argv:
                if os.getenv('MS4D_TRUSTED_TEST_HOST')!='1':raise RuntimeError('Trusted host opt-in required')
                with s.stage_from(lab/'native'/child/'Examples',s.digest(lab/'native'/child/'Examples')) as runtime:
                    assembled=matrix.n.st.build(s,runtime)
                    report=ids['control']['report']
                    content=json.loads((assembled/'cfg/templates'/(str(report)+'.json')).read_bytes())
                    cols={x['Name']:x['Scada'] for x in content['Dictionary']['DataSources']['0']['Columns'].values() if x['Name'].startswith('Point')}
                    assert [cols[f'Point{i:02d}']['Ref'] for i in (1,2,3)]==[str(v) for v in ids['control']['parameters']]
                    print('Compiled archive processing',[(sorted(x),x.get('Aggregation')) for x in cols.values()],flush=True)
                    assert [cols[f'Point{i:02d}']['ProcessingParameter'] for i in (1,2,3)]==[60,60,3600]
                    print('Compiled time divisors 60 60 3600',flush=True)
                    outputs=[[x['id'],x['name'],x['type']] for x in verified['results'][1]['parameters']]
                    asyncio.run(observe(assembled,outputs))
