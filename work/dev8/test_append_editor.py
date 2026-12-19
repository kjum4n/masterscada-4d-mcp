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
        extra=dict(panel,name='Extension',columns=2)
        additions=dict(owner=batch['owner'],existing_owner_id=owner,screen=extra,
                       equipment=[dict(name='PumpD'),dict(name='PumpE',values=dict(TargetRate=31))])
        args=dict(expected_revision=rev,template_id=tid,batch=additions)
        plan=await call('native_object_plan',**args)
        assert plan['verified'] and plan['status']=='append' and plan['preserved_instances']==3 and not plan['saved']
        assert plan['new_screen']=='Extension'
        print('PASS SDK trial on existing station, three previous instances retained',flush=True)
        saved=await call('native_object_apply',**args,plan_id=plan['plan_id'])
        assert saved['saved'] and saved['reopened'] and saved['audit']['preserved_instances']==3
        child=saved['revision']
        items=saved['instances']
        assert items[:3]==devices and len(items)==5
        assert all(x['parent']==owner for x in items)
        assert [next(p['value'] for p in x['parameters'] if p['name']=='TargetRate') for x in items]==['10','17','10','10','31']
        assert await screen(child,panel,original)==first
        second=await screen(child,extra,saved['audit']['created'])
        assert second==saved['panel'] and first['screen']['id']!=second['screen']['id']
        print('PASS two new instances and a separate panel, first panel, settings and links unchanged',flush=True)
        args.update(expected_revision=child)
        noop=await call('native_object_plan',**args)
        assert noop['status']=='unchanged' and noop['existing']==saved['audit']['created']
        same=await call('native_object_apply',**args,plan_id=noop['plan_id'])
        assert same==noop and not same['saved']
        await call('native_object_plan',**dict(args,batch=dict(additions,owner='Another')),error='existing owner name mismatch')
        undo=dict(expected_revision=child,target_revision=rev)
        key=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=key['plan_id']))['switched']
        prior=await call('native_object_library',expected_revision=rev,template_id=tid)
        assert prior['instances']==devices and await screen(rev,panel,original)==first
        print('PASS repeated append no-op, wrong owner rejected and parent restored',flush=True)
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
