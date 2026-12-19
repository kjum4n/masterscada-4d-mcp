import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
import periods
async def run(rev,info):
    async with client.connect() as (_,call):
        args=dict(expected_revision=rev,report=info['reports'][0]['id'],band='Samples')
        rows=[dict(Reading=i/2) for i in range(1,41)]
        checked=await call('native_report_filter_review',**args,samples=rows)
        print('Numeric band',checked['ranges'],checked['samples'],flush=True)
        assert not checked['contradiction'] and checked['samples']['matched']==19
        override=await call('native_report_filter_review',**args,overrides={'McpMinimum':15},samples=rows)
        assert override['contradiction'] and not override['default_contradiction']
        assert override['samples']['matched']==0 and override['ranges'][0]['contradiction']=='open_single_point'
        print('PASS numeric filter preview, unchanged defaults and zero matches',flush=True)
        if '--runtime' in sys.argv:
            proof=await call('native_report_filter_test',**args)
            print('Stimulsoft proof',proof['selection'],flush=True)
            assert proof['selection']['matched']==19 and proof['selection']['total']==190
            print('PASS isolated synthetic archive and post-stop Stimulsoft selection',flush=True)
        return checked['runtime_arguments'],override['runtime_arguments']

async def observe(folder,outputs,args,empty):
    from concurrent.futures import ThreadPoolExecutor
    import time
    import native_design as design
    import runtime_online as api
    version=json.loads((folder/'cfg/ProjInfo.json').read_bytes())['VersionEditsInfo']['ProjectVersion']
    os.environ['MS4D_DIAGNOSTIC_PROFILE']=json.dumps(dict(url=api.URL,project_id=s.DEMO_GUID,
        version=str(version),tags={name:[i,typ] for i,name,typ in outputs if name=='Reading'}))
    async with client.connect(profile='runtime') as (_,call):
        with ThreadPoolExecutor(max_workers=1) as executor:
            work=executor.submit(design.n.demo_bench.run,s,folder,outputs,{'finish':[0,175]}, {},
                judge=lambda rows:dict(scans=len(rows)),diagnostics=True)
            trace=folder/'bench/trace.jsonl'
            while not trace.exists() or trace.stat().st_size<40:
                if work.done():raise RuntimeError(work.result())
                time.sleep(.1)
            time.sleep(10)
            actual=await call('runtime_filter_preview',**args)
            print('Raw window',actual.get('rows'),actual.get('matched'),actual.get('matched_sum'),flush=True)
            assert actual['matched']==19 and actual['matched_sum']==190 and actual['excluded']==0
            ruled_out=await call('runtime_filter_preview',**empty)
            assert ruled_out['rows'] and not ruled_out['matched'] and ruled_out['matched_sum'] is None
            evidence=work.result()
            assert evidence['stopped'] and evidence['imitation'] and not evidence['tag_writes']
            assert (await call('runtime_filter_preview',**args))==dict(connection='disconnected')
            print('PASS report arguments through runtime profile, unchanged and conflicting limits',flush=True)
forms=[dict(name=name,title=name,unit='m',metric='mean',kind=kind,
            start='2024-01-01T00:00:00',end=end)
        for name,kind,end in [('Daily','day','2024-01-02T00:00:00'),('Monthly','month','2024-02-01T00:00:00')]]
req=periods.fixture(forms[:1])
req['steps'].append(dict(op='filter_test',name=forms[0]['name'],reportFilters=[
    dict(column='Reading',op='GreaterThan',value=5,parameter='McpMinimum'),
    dict(column='Reading',op='LessThan',value=15)]))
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
            shutil.copytree(s.lab/'baseline',lab/'baseline')
            shutil.copyfile(s.lab/'baseline.sha256',lab/'baseline.sha256')
            (lab/'archives').mkdir()
            (lab/'user').mkdir()
            (lab/'jobs').mkdir()
            (lab/'current.txt').write_text('baseline')
            rev=stage.name
            folder=lab/'native'/rev/'Examples'
            shutil.copytree(stage/'Examples',folder)
            receipt=json.dumps(dict(revision=rev,files={x:s.sha(stage/'Examples'/x) for x in s.FILES},parent=None,rows=[]))
            for name in (rev+'.json','active.json'):(lab/'native'/name).write_text(receipt)
            args,empty=asyncio.run(run(rev,ids))
            if '--live' in sys.argv:
                if os.getenv('MS4D_TRUSTED_TEST_HOST')!='1':raise RuntimeError('Trusted host opt-in required')
                import native_design as design
                assembled=design.n.st.build(s,stage)
                outputs=[[x['id'],x['name'],x['type']] for x in verified['results'][1]['parameters']]
                asyncio.run(observe(assembled,outputs,args,empty))
