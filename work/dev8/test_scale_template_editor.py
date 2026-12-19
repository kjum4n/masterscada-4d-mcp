import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
from test_pen_editor import request
async def run(rev,ids):
    async with client.connect() as (_,call):
        source,target,other=ids
        args=dict(source=source,targets=[target],fields=['Hi','Lo'])
        blocked=await call('native_analog_template_preview',expected_revision=rev,**dict(args,targets=[target,other]))
        assert blocked['blocked'] and blocked['plan_arguments'] is None and not blocked['edits']
        preview=await call('native_analog_template_preview',expected_revision=rev,**args)
        assert not preview['blocked'] and preview['unit']=='m' and len(preview['targets'][0]['changes'])==2
        assert all(x['field'] in ('Hi','Lo') for x in preview['targets'][0]['changes'])
        args.update(copy_priorities=True,prefix_messages=True)
        preview=await call('native_analog_template_preview',expected_revision=rev,**args)
        assert not preview['blocked'] and len(preview['targets'][0]['changes'])==6
        print('PASS staged template, scoped messages, two priorities and blocked mixed batch',flush=True)
        plan=await call('native_analog_scale_plan',**preview['plan_arguments'])
        saved=await call('native_analog_scale_apply',**preview['plan_arguments'],plan_id=plan['plan_id'])
        child=saved['revision']
        assert saved['saved'] and saved['signals'][0]['id']==target
        row=saved['signals'][0]
        assert row['messages']['Hi']=='Mirror / Synthetic upper limit' and row['messages']['Lo']=='Mirror / Synthetic lower limit'
        assert row['priorities']['Lo']==row['priorities']['Hi']==500
        repeat=await call('native_analog_template_preview',expected_revision=child,**args)
        assert not repeat['blocked'] and not repeat['edits'] and repeat['plan_arguments'] is None
        undo=dict(expected_revision=child,target_revision=rev)
        restore=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=restore['plan_id']))['switched']
        assert preview==await call('native_analog_template_preview',expected_revision=rev,**args)
        print('PASS transferred thresholds, cleared diff, restored original')

req=request(True)
next(x for x in req['steps'] if x['op']=='design_test')['design']['seed_scale']=True
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        params={x['name']:x['id'] for x in verified['results'][1]['parameters']}
        ids=[params[k] for k in ('Level','Mirror','Raw')]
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
