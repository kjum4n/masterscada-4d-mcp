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
    async with client.connect() as (_,call):
        rid=info['actual']['report']
        control=info['control']['report']
        signals=info['actual']['parameters']
        expected=[dict(source='Readings',column='Point%02d'%(i+1),signal=v) for i,v in enumerate(signals)]
        async def check(revision,report=rid):
            return await call('native_report_binding_check',expected_revision=revision,report=report,expected=expected)
        baseline=await check(rev)
        assert baseline['passed'],baseline
        moves=[dict(expected[i],current_signal=signals[i],signal=signals[1-i]) for i in (0,1)]
        args=dict(expected_revision=rev,report=rid,moves=moves)
        plan=await call('native_report_rewire_plan',**args)
        assert plan['verified'] and not plan['saved'] and plan['changed_count']==2
        affected=plan['impact']['uses']
        assert {x['column'] for x in affected}=={'Readings.Point01','Readings.Point02'}
        assert any(x.get('aggregate')=='Avg' for x in affected)
        operands=[x for x in affected if x.get('arithmetic')]
        assert len(operands)==2 and {x['column'] for x in operands}=={'Readings.Point01','Readings.Point02'}
        assert len({x['component'] for x in operands})==1 and all(x['signal']!=x['new_signal'] for x in operands)
        print('PASS computed cell, both signal dependencies traced before rewire',flush=True)
        check_sum=await call('native_report_reference_check',expected_revision=rev,report=control)
        assert any(x.get('aggregate')=='Sum' for x in check_sum['uses'])
        print('PASS aggregate impact',len(affected),flush=True)
        print('PASS report column plan and template readback',flush=True)
        await call('native_report_rewire_apply',**args,plan_id='bad',error='column plan mismatch')
        result=await call('native_report_rewire_apply',**args,plan_id=plan['plan_id'])
        child=result['revision']
        assert result['saved'] and result['verified']
        test=await check(child)
        assert [x['state'] for x in test['checked']]==['wrong_signal']*2+['match']*(len(signals)-2)
        assert (await check(child,control))['passed']
        print('PASS two misplaced columns detected, control report preserved',flush=True)
        await call('native_report_rewire_plan',**dict(args,expected_revision=child),error='unexpected column provider')
        noop=[dict(x,current_signal=x['signal']) for x in moves]
        keep=await call('native_report_rewire_plan',expected_revision=child,report=rid,moves=noop)
        assert keep['changed_count']==0
        undo=dict(expected_revision=child,target_revision=rev)
        restore=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=restore['plan_id']))['switched']
        assert await check(rev)==baseline
        print('PASS archive bindings, no duplicate change, stale provider rejected, undo')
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
            asyncio.run(run(rev,ids))
