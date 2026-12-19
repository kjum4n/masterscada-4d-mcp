import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
from test_pen_editor import request
async def run(rev,params,existing):
    async with client.connect() as (_,call):
        async def read(r,ids):
            return (await call('native_alarm_bindings',expected_revision=r,ids=ids))['alarms']
        old=await read(rev,[existing])
        assert len(old[0]['providers'])==1
        defs=[dict(name='FirstTest',message='Alarm one',severity=3,source=params['Low']),
              dict(name='SecondTest',message='Alarm two',severity=5,source=params['Mid'])]
        args=dict(expected_revision=rev,definitions=defs)
        plan=await call('native_alarm_create_plan',**args)
        assert plan['created_count']==2 and not plan['saved']
        print('PASS new local alarm plan',flush=True)
        await call('native_alarm_create_apply',**args,plan_id='bad',error='alarm plan mismatch')
        saved=await call('native_alarm_create_apply',**args,plan_id=plan['plan_id'])
        assert saved['saved'] and saved['created_count']==2
        current=saved['revision']
        alarms=[x['alarm'] for x in saved['results']]
        assert await read(current,[existing]+[x['id'] for x in alarms])==old+alarms
        noop=await call('native_alarm_create_plan',expected_revision=current,definitions=defs)
        assert noop['created_count']==0
        await call('native_alarm_create_plan',expected_revision=current,definitions=[dict(defs[0],name='Disposable'),dict(defs[1],severity=1)],error='different settings')
        assert (await read(current,[existing]))==old
        undo=dict(expected_revision=current,target_revision=rev)
        proposal=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=proposal['plan_id']))['switched']
        assert await read(rev,[existing])==old
        print('PASS alarm binding, saved copy, no duplicate, batch conflict and undo')
        return current,alarms

def prove_runtime(source,signals,created):
    """Use only the child revision created in this test from the freshly isolated fixture."""
    import sqlite3
    from contextlib import closing
    import native_design as d
    if os.getenv('MS4D_TRUSTED_TEST_HOST')!='1':raise RuntimeError('Trusted host opt-in required')
    with s.stage_from(source,s.digest(source)) as runtime:
        folder=d.n.st.build(s,runtime)
        outputs=[[i['id'],i['name'],i['type']] for i in signals]
        result=d.n.demo_bench.run(s,folder,outputs,{'finish':[0,235]}, {},
                         judge=lambda rows:d.judge_trace(rows,dict(raw_min=0,raw_max=10000,scaled_min=0,scaled_max=1200)))
        assert result['stopped'] and result['imitation'] and not result['tag_writes']
        path=s.local(folder/'bench/EventsData.db')
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            db.execute('pragma trusted_schema=OFF')
            db.execute('pragma query_only=ON')
            for item in created:
                events=db.execute("""select r.UpdateType,r.Time,r.ActiveTime,r.Severity,r.Message
                    from events_recs r join events_alarms a on a.ArchiveAlarmId=r.ArchiveAlarmId
                    where a.ItemId=? order by r.RecId limit 32""",(item['id'],)).fetchall()
                print(item['name'],'transitions',[x[0] for x in events],flush=True)
                assert all(sv==item['severity'] and text==item['message'] for _,_,_,sv,text in events)
                started={origin for op,when,origin,_,_ in events if op==1 and when==origin}
                assert len(started)>=2 and any(op==2 and origin in started and when>origin for op,when,origin,_,_ in events)
        print('PASS isolated Runtime, both new alarm sources, event records and clears, no tag writes')


req=request()
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        params={x['name']:x['id'] for x in verified['results'][1]['parameters']}
        existing=next(x['id'] for x in verified['results'][4] if x['kind']=='alarm')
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
            child,alarms=asyncio.run(run(rev,params,existing))
            if '--runtime' in sys.argv:
                prove_runtime(lab/'native'/child/'Examples',verified['results'][1]['parameters'],alarms)
