import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
import demo_diagram as dg

async def run(rev,ids):
    async with client.connect(profile='bench') as (_,call):
        snapshot=await call('bench_preflight')
        if '--runtime' in sys.argv:
            print('Bench snapshot',snapshot,flush=True)
            assert snapshot['preflight_passed'] and not snapshot['started'],snapshot
        if '--check-only' in sys.argv:return
        for program,case in zip(ids,fixtures,strict=True):
            args=dict(expected_revision=rev,program_id=program,frames=case['frames'])
            timers=case['spec']['name']=='PulseNetwork'
            if timers:
                args['windows']=[dict(signal='Delayed',start=35,earliest=39,latest=42,end=43,to=True),
                                 dict(signal='PulseOut',start=37,earliest=39,latest=42,end=43,to=False),
                                 dict(signal='HoldOff',start=45,earliest=49,latest=52,end=53,to=False)]
            plan=await call('native_sequence_plan',**args)
            assert plan['checks']==sum(len(r['expect']) for r in case['frames']) and not plan['unverified_outputs']
            print('PASS preview',case['spec']['name'],plan['checks'],flush=True)
            if '--compile' in sys.argv:
                built=await call('native_sequence_plan',**args,compile_demo=True)
                assert built['compiled'] and not built['runtime_started'] and built['plan_id']==plan['plan_id']
                assert built['imitation'] and not built['plc_connections']
                print('PASS compiled without Runtime',case['spec']['name'],flush=True)
            if '--timers-only' in sys.argv and not timers:continue
            if '--runtime' in sys.argv and ('--lad-only' not in sys.argv or case['spec']['language']=='LAD'):
                await call('native_sequence_test',**args,plan_id='stale',error='sequence plan mismatch')
                if timers:
                    altered=dict(args,windows=args['windows'][:1])
                    await call('native_sequence_test',**altered,plan_id=plan['plan_id'],error='sequence plan mismatch')
                proof=await call('native_sequence_test',**args,plan_id=plan['plan_id'])
                out=proof['runtime']
                assert proof['compiled'] and not proof['source_project_executed'] and out['stopped'] and not out['tag_writes']
                failed=[r for r in out['checks'] if not r['passed']]
                print('Runtime',case['spec']['name'],out['passed_count'],plan['checks'],failed[:5],flush=True)
                if timers:
                    print('Edges',out['windows'],flush=True)
                    assert len(out['windows'])==3 and all(x['passed'] for x in out['windows'])
                assert out['passed'] and out['passed_count']==plan['checks'],out

fixtures=[json.loads((Path(__file__).parent/file).read_bytes()) for file in ('fbd_timers.json','fbd_counters.json','lad_blocks.json')]
specs=[dg.Spec(**case['spec']) for case in fixtures]
req=dg.recipe(specs[0])
for spec in specs[1:]:req['steps'].extend(dg.recipe(spec)['steps'][1:])
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        ids=[verified['results'][i]['id'] for i in (2,4,6)]
        index=[dict(id=i,name=spec.name,language=spec.language,group_id=None) for i,spec in zip(ids,specs,strict=True)]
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
            if '--runtime' in sys.argv or '--compile' in sys.argv:
                shutil.copytree(s.lab/'baseline',lab/'baseline')
                shutil.copyfile(s.lab/'baseline.sha256',lab/'baseline.sha256')
            (lab/'user').mkdir()
            (lab/'jobs').mkdir()
            (lab/'current.txt').write_text('baseline')
            rev=stage.name
            folder=lab/'native'/rev/'Examples'
            shutil.copytree(stage/'Examples',folder)
            receipt=json.dumps(dict(revision=rev,files={x:s.sha(stage/'Examples'/x) for x in s.FILES},parent=None,rows=index))
            for name in (rev+'.json','active.json'):(lab/'native'/name).write_text(receipt)
            asyncio.run(run(rev,ids))
