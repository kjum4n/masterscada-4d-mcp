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
        selected=[by_name['Сигнал_1_'+str(i)]['widget'] for i in range(3)]
        others=sorted({x['widget'] for x in data['items']}-set(selected))
        args=dict(screen=screen,ids=selected,neighbors=others,columns=1,x=60,y=190,gap_y=32)
        conflict=await call('native_screen_grid_preview',expected_revision=rev,**dict(args,y=462))
        assert conflict['blocked'] and not conflict['batch'] and conflict['review']['counts']['command_overlap']
        preview=await call('native_screen_grid_preview',expected_revision=rev,**args)
        assert not preview['blocked'] and preview['changed']==3 and preview['batch']
        print('PASS protected stationary command, clear batch of three',flush=True)
        plan=await call('native_design_plan',expected_revision=rev,batch=preview['batch'])
        assert plan['verified'] and len(plan['changes'])==3
        saved=await call('native_design_apply',expected_revision=rev,batch=preview['batch'],plan_id=plan['plan_id'])
        child=saved['revision']
        assert saved['saved']
        confirm=await call('native_screen_grid_preview',expected_revision=child,**args)
        assert not confirm['blocked'] and confirm['changed']==0 and confirm['batch'] is None
        after=await call('native_screen_bindings',expected_revision=child,screen=screen,limit=100)
        assert after['items']==data['items']
        undo=dict(expected_revision=child,target_revision=rev)
        restore=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=restore['plan_id']))['switched']
        assert preview==await call('native_screen_grid_preview',expected_revision=rev,**args)
        print('PASS grid reopen, preserved 26 routes, no-op and restore',flush=True)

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
