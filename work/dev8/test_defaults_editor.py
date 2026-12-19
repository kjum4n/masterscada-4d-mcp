import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
async def run(rev):
    async with client.connect() as (_,call):
        panel=dict(name='Overview',title='Pumps',value='TargetRate',status='Running',unit='m3',columns=3)
        batch=dict(name='DemoUnit',owner='DemoStation',screen=panel,
                   parameters=[dict(name='TargetRate',type='INT',value=10),dict(name='Running',type='BOOL',value=False)],
                   equipment=[dict(name='PumpA'),dict(name='PumpB',values=dict(TargetRate=17)),dict(name='PumpC')])
        key=await call('native_object_plan',expected_revision=rev,batch=batch)
        initial=await call('native_object_apply',expected_revision=rev,batch=batch,plan_id=key['plan_id'])
        rev=initial['revision']
        template=initial['template']
        tid=template['id']
        expected=next(x for x in template['parameters'] if x['name']=='TargetRate')
        options=dict(expected_revision=rev,template_id=tid)
        settings=[dict(parameter=expected['id'],expected='10',value=24)]
        print('PASS template created, three pumps and individual setting',flush=True)
        before=await call('native_object_library',**options)
        plan=await call('native_template_defaults_plan',**options,settings=settings)
        print('Default readback',[(e['before'],e['after'],e['status']) for e in plan['effects']],flush=True)
        assert not plan['saved'] and sorted(x['after'] for x in plan['effects'])==['17','24','24']
        assert await call('native_object_library',**options)==before
        await call('native_template_defaults_apply',**options,settings=settings,plan_id='0'*64,error='default plan mismatch')
        saved=await call('native_template_defaults_apply',**options,settings=settings,plan_id=plan['plan_id'])
        assert saved['saved'] and saved['effects']==plan['effects']
        child=saved['revision']
        repeated=await call('native_template_defaults_plan',expected_revision=child,template_id=tid,
                            settings=[dict(settings[0],expected='24')])
        assert not repeated['changes'] and not repeated['effects']
        probe=dict(owner=batch['owner'],screen=panel,instance_ids=[i['id'] for i in before['instances']])
        readback=await call('native_equipment_screen',expected_revision=child,template_id=tid,query=probe)
        assert readback['verified'] and '24' in readback['svg'] and '17' in readback['svg']
        ids=[x['id'] for x in before['instances']]
        select=dict(expected_revision=child,template_id=tid,parameters=[expected['id']])
        locked=await call('native_instance_settings_preview',**select,targets=ids)
        assert locked['protected']==1 and not locked['batch']
        transfer=dict(source=ids[1],targets=[ids[0],ids[2]])
        proposal=await call('native_instance_settings_preview',**select,**transfer)
        assert proposal['valid'] and len(proposal['batch']['changes'])==2
        copy_args=dict(expected_revision=child,template_id=tid,batch=proposal['batch'])
        token=await call('native_object_plan',**copy_args)
        copied=await call('native_object_apply',**copy_args,plan_id=token['plan_id'])
        dest=copied['revision']
        same=await call('native_instance_settings_preview',**dict(select,expected_revision=dest),**transfer)
        assert same['valid'] and not same['batch'] and all(x['before']=='17' for x in same['rows'])
        undo=dict(expected_revision=dest,target_revision=child)
        token=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=token['plan_id']))['switched']
        print('PASS protected custom value, checked transfer to two instances, no-op and undo',flush=True)
        undo=dict(expected_revision=child,target_revision=rev)
        token=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=token['plan_id']))['switched']
        assert await call('native_object_library',**options)==before
        print('PASS changed two inherited values, preserved override and panel wiring, repeated safely and restored',flush=True)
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
