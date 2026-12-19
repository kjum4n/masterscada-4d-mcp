"""Opt-in integration test using a temporary synthetic ST project. No physical I/O."""
import sys,os,json,time,asyncio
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
    for k in ['Frozen','SimQuality']:
        steps['object']['parameters'].append(dict(name=k,type='BOOL',value='False'))
        unit['variables'].append(dict(name=k,direction='output',type='BOOL',initial='False'))
    unit['body']+='\nFrozen := TRUE;\nSimQuality := ScanNo MOD 20 < 10;'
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
                version=str(version),tags={k:[i,t] for i,k,t in outputs}))
            with ThreadPoolExecutor(max_workers=1) as executor:
                work=executor.submit(d.n.demo_bench.run,store,folder,outputs,{'finish':[0,210]}, {},
                                     judge=lambda rows:d.judge_trace(rows,scale),diagnostics=True)
                trace=folder/'bench/trace.jsonl'
                while not trace.exists() or trace.stat().st_size<40:
                    if work.done():raise RuntimeError(work.result())
                    time.sleep(.1)
                asyncio.run(check(work))

async def check(work):
    async with connect() as (_,call):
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
        print('Shutdown',work.result(),flush=True)
        assert (await call('runtime_status'))['connection']=='disconnected'
        assert (await call('runtime_read',tags=['Level']))=={'connection':'disconnected'}
        print('PASS same stdio session detected stopped Runtime, no cached values')

if __name__=='__main__':main()
