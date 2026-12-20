import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
async def run(rev,screen):
    async with client.connect() as (_,call):
        data=await call('native_screen_bindings',expected_revision=rev,screen=screen,limit=100)
        print(data['counts'],len(data['issues']),flush=True)
        assert data['counts']==dict(display=16,command=10)
        by_name={r['name']:r for r in data['items']}
        a,b=by_name['Сигнал_1_0'],by_name['Сигнал_2_0']
        print('Source paths',[(x['name'],x.get('owner_name'),[i['name'] for i in x.get('signal_path',[])]) for x in data['items']][:8],flush=True)
        pairs=[dict(template=by_name[key]['widget'],candidate=by_name[key.replace('_1','_2',1)]['widget'])
               for key in ['Сигнал_1_0','Сигнал_1_1','Сигнал_1_2','Режим_1','СостояниеРМУ_1','РМУ_1','Пуск_1','Стоп_1']]
        pattern=dict(screen=screen,template_owner=a['owner'],candidate_owner=b['owner'],pairs=pairs)
        check=await call('native_screen_template_check',expected_revision=rev,**pattern)
        assert check['passed'] and check['matched']==8,check
        groups=[dict(owner=a['owner'],widgets=[q['template'] for q in pairs]),
                dict(owner=b['owner'],widgets=[q['candidate'] for q in pairs])]
        async def audit(revision):
            return await call('native_screen_owner_check',expected_revision=revision,screen=screen,groups=groups)
        initial=await audit(rev)
        assert initial['passed'] and initial['matched_routes']==16 and initial['display_swap_preview'] is None
        print('PASS template commands and displays',flush=True)
        def patch(left,right):
            return dict(terminal=left['terminal'],current_signal=left['signal'],signal=right['signal'])
        args=dict(expected_revision=rev,screen=screen,patches=[patch(a,b),patch(b,a)])
        plan=await call('native_display_swap_plan',**args)
        assert plan['verified'] and not plan['saved'] and plan['changed_count']==2 and plan['commands_preserved']==10
        print('PASS display plan',flush=True)
        await call('native_display_swap_apply',**args,plan_id='bad',error='display plan mismatch')
        await call('native_display_swap_plan',expected_revision=rev,screen=screen,
                   patches=[patch(by_name['Пуск_1'],by_name['Пуск_1'])],error='simple display input')
        result=await call('native_display_swap_apply',**args,plan_id=plan['plan_id'])
        child=result['revision']
        assert result['saved'] and result['commands_preserved']==10
        after=await call('native_screen_bindings',expected_revision=child,screen=screen,limit=100)
        check=await call('native_screen_template_check',expected_revision=child,**pattern)
        assert not check['passed'] and check['matched']==7 and check['issues'][0]['code']=='wrong_template_owner',check
        print('PASS crossed owner detected',flush=True)
        new={x['name']:x for x in after['items']}
        assert new[a['name']]['signal']==b['signal'] and new[b['name']]['signal']==a['signal']
        assert all(new[x['name']]==x for x in data['items'] if x['direction']=='command')
        await call('native_display_swap_plan',**dict(args,expected_revision=child),error='unexpected display source')
        noop=dict(expected_revision=child,screen=screen,patches=[patch(new[a['name']],new[a['name']])])
        nop=await call('native_display_swap_plan',**noop)
        assert not (await call('native_display_swap_apply',**noop,plan_id=nop['plan_id']))['saved']
        mismatch=await audit(child)
        assert not mismatch['passed'] and mismatch['issue_count']==2 and mismatch['matched_routes']==14
        repair=mismatch['display_swap_preview']
        diff=await call('native_screen_route_diff',expected_revision=child,screen=screen,limit=1)
        assert diff['baseline']==rev and diff['changed']==2 and diff['unchanged']==24 and diff['more'],diff
        assert diff['commands_unchanged'] and diff['counts']=={'signal_changed':2}
        assert sorted(diff['display_restore_preview']['patches'],key=lambda r:r['terminal'])==sorted(repair['patches'],key=lambda r:r['terminal'])
        verified=await call('native_display_swap_plan',**repair)
        assert verified['verified'] and verified['changed_count']==2 and verified['commands_preserved']==10
        corrected=await call('native_display_swap_apply',**repair,plan_id=verified['plan_id'])
        fixed=corrected['revision']
        assert corrected['commands_preserved']==10 and (await audit(fixed))['passed']
        assert (await call('native_screen_template_check',expected_revision=fixed,**pattern))['passed']
        baseline=await call('native_screen_route_diff',expected_revision=fixed,screen=screen,depth=2)
        assert baseline['complete'] and baseline['changed']==0 and baseline['unchanged']==26,baseline
        print('PASS two changed display sources, no command changes, clean depth-2 comparison',flush=True)
        print('PASS owner review, display correction after reopen, all ten command routes preserved',flush=True)
        for current,target in ((fixed,child),(child,rev)):
            undo=dict(expected_revision=current,target_revision=target)
            restore=await call('native_restore_plan',**undo)
            assert (await call('native_restore_apply',**undo,plan_id=restore['plan_id']))['switched']
            assert (await audit(target))['passed']==(target==rev)
        assert data==await call('native_screen_bindings',expected_revision=rev,screen=screen,limit=100)
        print('PASS swapped two indicators, preserved 10 commands, refused command and stale source, no-op and rollback')
_,steps=ms.scenario_steps('station')
req=dict(steps=[ms.clean_step(x) for x in steps])
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        screen=verified['results'][4]['id']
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
            asyncio.run(run(rev,screen))
