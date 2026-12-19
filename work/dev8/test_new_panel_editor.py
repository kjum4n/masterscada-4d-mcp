import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
async def run(rev):
    async with client.connect(profile='objects') as (_,call):
        panel=dict(name='Overview',title='Pumps',value='TargetRate',status='Running',unit='m3',columns=3)
        batch=dict(name='DemoUnit',owner='DemoStation',screen=panel,
                   parameters=[dict(name='TargetRate',type='INT',value=10),dict(name='Running',type='BOOL',value=False)],
                   equipment=[dict(name='PumpA'),dict(name='PumpB',values=dict(TargetRate=17)),dict(name='PumpC')])
        key=await call('native_object_plan',expected_revision=rev,batch=batch)
        initial=await call('native_object_apply',expected_revision=rev,batch=batch,plan_id=key['plan_id'])
        rev=initial['revision']
        template=initial['template']
        tid=template['id']
        devices=initial['instances']
        original=[x['id'] for x in devices]
        owner=devices[0]['parent']
        async def screen(revision,config,ids):
            query=dict(owner=batch['owner'],screen=config,instance_ids=ids)
            result=await call('native_equipment_screen',expected_revision=revision,template_id=tid,query=query)
            assert result['verified']
            return result['panel']
        first=await screen(rev,panel,original)
        chosen=[original[2],original[0]]
        subset=dict(panel,name='Selected',title='Selected pumps',columns=2)
        spec=dict(owner=batch['owner'],screen=subset,instance_ids=chosen)
        args=dict(expected_revision=rev,template_id=tid,query=spec)
        plan=await call('native_equipment_panel_plan',**args)
        assert plan['status']=='create' and not plan['saved'] and not plan['screen_id']
        assert plan['bindings']==8 and plan['owner_id']==owner and plan['instances']==chosen
        assert plan['svg'].index('PumpC')<plan['svg'].index('PumpA') and 'PumpB' not in plan['svg']
        print('PASS new panel staging, order C then A, eight bindings',flush=True)
        await call('native_equipment_panel_apply',**args,plan_id='stale',error='panel plan mismatch')
        saved=await call('native_equipment_panel_apply',**args,plan_id=plan['plan_id'])
        assert saved['saved'] and saved['verified'] and saved['status']=='created' and saved['svg']==plan['svg']
        child=saved['revision']
        existing=await screen(child,subset,chosen)
        assert existing['screen']['id']==saved['screen_id'] and await screen(child,panel,original)==first
        print('PASS both panels reopened and original unaffected',flush=True)
        args.update(expected_revision=child)
        same=await call('native_equipment_panel_plan',**args)
        assert same['status']=='unchanged' and same['screen_id']==saved['screen_id']
        assert await call('native_equipment_panel_apply',**args,plan_id=same['plan_id'])==same
        undo=dict(expected_revision=child,target_revision=rev)
        token=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=token['plan_id']))['switched']
        assert await screen(rev,panel,original)==first
        print('PASS idempotent reuse, no rewrite and rollback',flush=True)
_,steps=ms.scenario_steps('station')
req=dict(steps=[ms.clean_step(x) for x in steps])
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
            asyncio.run(run(rev))
