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
        print('PASS template commands and displays',flush=True)
        used={i for pair in pairs for i in pair.values()}
        others=sorted({x['widget'] for x in data['items']}-used)
        args=dict(**pattern,dx=330,dy=5,neighbors=others,copy_size=True)
        wrong=[dict(p) for p in pairs]
        wrong[-1]['candidate'],wrong[-2]['candidate']=wrong[-2]['candidate'],wrong[-1]['candidate']
        await call('native_screen_pattern_preview',expected_revision=rev,**dict(args,pairs=wrong),error='unverified routes')
        clash=await call('native_screen_pattern_preview',expected_revision=rev,**dict(args,dx=0))
        assert clash['blocked'] and not clash['batch'] and clash['review']['counts']['command_overlap']
        preview=await call('native_screen_pattern_preview',expected_revision=rev,**args)
        print('Pattern preview',preview['changed'],preview['review']['counts'],flush=True)
        assert not preview['blocked'] and preview['changed']==8
        batch=preview['batch']
        assert all(set(x['fields'])=={'y'} for x in batch['items'])
        plan=await call('native_design_plan',expected_revision=rev,batch=batch)
        saved=await call('native_design_apply',expected_revision=rev,batch=batch,plan_id=plan['plan_id'])
        assert saved['saved']
        child=saved['revision']
        after=await call('native_screen_bindings',expected_revision=child,screen=screen,limit=100)
        assert after['items']==data['items']
        again=await call('native_screen_pattern_preview',expected_revision=child,**args)
        assert not again['blocked'] and again['changed']==0 and again['batch'] is None
        undo=dict(expected_revision=child,target_revision=rev)
        restore=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=restore['plan_id']))['switched']
        assert preview==await call('native_screen_pattern_preview',expected_revision=rev,**args)
        print('PASS eight widgets, 26 routes, overlap and wrong pair blocked, no-op and restore')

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
