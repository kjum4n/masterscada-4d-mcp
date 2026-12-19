import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
from test_pen_editor import request
async def run(rev,ids):
    async with client.connect() as (_,call):
        async def read(version):
            return (await call('native_analog_scales',expected_revision=version,ids=ids))['signals']
        before=await read(rev)
        level=before[0]
        print('Level',level,flush=True)
        assert level['editable'] and not level['issues'] and level['values']['Hi']==850 and level['values']['Lo']==180
        assert not before[1]['editable'] and before[1]['issues']==['not_analog']
        assert not before[2]['editable']
        edit=dict(id=ids[0],expected=dict(Hi=850,Lo=180,HiText='Synthetic upper limit',LoText='Synthetic lower limit',
                    HiPriority=500,LoPriority=500),values=dict(Hi=720,Lo=250,HiText='Bench high warning',
                    LoText='Bench low warning',HiPriority=620,LoPriority=410))
        args=dict(expected_revision=rev,edits=[edit])
        plan=await call('native_analog_scale_plan',**args)
        assert len(plan['changes'])==6 and not plan['saved']
        print('PASS analog plan',flush=True)
        await call('native_analog_scale_apply',**args,plan_id='bad',error='analog plan mismatch')
        await call('native_analog_scale_plan',expected_revision=rev,
                   edits=[dict(edit,values=dict(edit['values'],Hi=120,Lo=220))],error='ordering')
        saved=await call('native_analog_scale_apply',**args,plan_id=plan['plan_id'])
        child=saved['revision']
        assert saved['saved']
        after=await read(child)
        assert after[1:]==before[1:] and after[0]==dict(level,values=dict(level['values'],Hi=720,Lo=250),
            messages=dict(level['messages'],Hi='Bench high warning',Lo='Bench low warning'),
            priorities=dict(level['priorities'],Hi=620,Lo=410))
        await call('native_analog_scale_plan',expected_revision=child,edits=[edit],error='stale threshold')
        noop=await call('native_analog_scale_plan',expected_revision=child,edits=[dict(edit,expected=edit['values'])])
        assert not noop['changes']
        undo=dict(expected_revision=child,target_revision=rev)
        restore=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=restore['plan_id']))['switched']
        assert await read(rev)==before
        print('PASS scale saved, non-target controls, archive, stale guard, no-op and undo')
        return child,saved['runtime_expectations'][0]

async def observe_child(folder,outputs,expected):
    from concurrent.futures import ThreadPoolExecutor
    import time
    import native_design as design
    import runtime_online as api
    version=json.loads((folder/'cfg/ProjInfo.json').read_bytes())['VersionEditsInfo']['ProjectVersion']
    os.environ['MS4D_DIAGNOSTIC_PROFILE']=json.dumps(dict(url=api.URL,project_id=s.DEMO_GUID,
        version=str(version),tags={name:[i,typ] for i,name,typ in outputs}))
    with ThreadPoolExecutor(max_workers=1) as executor:
        async with client.connect() as (_,call):
            work=executor.submit(design.n.demo_bench.run,s,folder,outputs,{'finish':[0,235]}, {},
                judge=lambda rows:dict(scans=len(rows)),diagnostics=True)
            trace=folder/'bench/trace.jsonl'
            while not trace.exists() or trace.stat().st_size<40:
                if work.done():raise RuntimeError(work.result())
                time.sleep(.1)
            seen=set()
            for i in range(6):
                current=await call('runtime_scale_read',tags=['Level'],seconds=2)
                row=current['tags']['Level']
                values={key:entry['value'] for key,entry in row['scale'].items()}
                assert values['Hi']==720 and values['Lo']==250
                for key,states in row['activity'].items():
                    if states['observed_true']:seen.add(key)
                print('Saved scale in Runtime',row['last']['value'],values,flush=True)
            compared=await call('runtime_scale_check',expected={'Level':expected})
            assert compared['passed'] and len(compared['tags']['Level']['fields'])==4,compared
            old=dict(expected,thresholds=dict(Lo=180,Hi=850))
            mismatch=await call('runtime_scale_check',expected={'Level':old})
            assert not mismatch['passed'] and mismatch['tags']['Level']['outcome']=='different'
            assert sum(x['state']=='different' for x in mismatch['tags']['Level']['fields'])==2
            await call('runtime_scale_check',expected={'Raw':expected},error='signal ID or type mismatch')
            print('PASS verified scale, two mismatches and wrong alias refused',flush=True)
            alarm=await call('runtime_alarm_cycles',seconds=60,page_size=4,pages=8,min_severity=400)
            observed={(r['message'],r['severity']) for r in alarm['cycles']}
            print('Archived AI messages and priorities',observed,flush=True)
            assert not alarm['possibly_more'] and observed=={('Bench high warning',620),('Bench low warning',410)}
            assert not alarm['paired_only']['overlap_ms']
            result=work.result()
            assert result['stopped'] and result['imitation'] and not result['tag_writes']
            assert seen=={'ActiveHi','ActiveLo'}
            assert (await call('runtime_status'))['connection']=='disconnected'
            print('PASS changed thresholds in isolated Runtime and both active conditions')

req=request()
next(x for x in req['steps'] if x['op']=='design_test')['design']['seed_scale']=True
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        params={x['name']:x['id'] for x in verified['results'][1]['parameters']}
        ids=[params[k] for k in ('Level','Raw','Fault')]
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
            child,expected=asyncio.run(run(rev,ids))
            if '--runtime' in sys.argv:
                if os.getenv('MS4D_TRUSTED_TEST_HOST')!='1':raise RuntimeError('Trusted host opt-in required')
                import native_design as design
                source=lab/'native'/child/'Examples'
                with s.stage_from(source,s.digest(source)) as runtime:
                    assembled=design.n.st.build(s,runtime)
                    outputs=[[x['id'],x['name'],x['type']] for x in verified['results'][1]['parameters']]
                    asyncio.run(observe_child(assembled,outputs,expected))
