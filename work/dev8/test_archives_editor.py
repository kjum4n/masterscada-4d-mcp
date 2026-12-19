import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
from test_pen_editor import request
async def run(rev,ids,template,screen):
    async with client.connect() as (_,call):
        async def read(version):
            return (await call('native_signal_archives',expected_revision=version,ids=ids))['signals']
        async def coverage(version):
            return await call('native_archive_coverage',expected_revision=version,screens=[screen])
        original=await coverage(rev)
        assert original['counts']==dict(disabled=3),original
        old=await read(rev)
        print('Initial',[(x['name'],x['enabled'],x['template_name']) for x in old],flush=True)
        assert old[0]['enabled'] and old[0]['template']==template
        assert all(not x['enabled'] for x in old[1:])
        def target(x,enable):
            return dict(id=x['id'],enabled=enable,expected_enabled=x['enabled'],expected_template=x['template'],
                **(dict(template=template) if enable else {}))
        targets=[target(x,True) for x in old[1:]]
        args=dict(expected_revision=rev,targets=targets)
        plan=await call('native_signal_archive_plan',**args)
        assert len(plan['changes'])>=2 and not plan['saved']
        print('Verified edit',plan['changes'],flush=True)
        await call('native_signal_archive_apply',**args,plan_id='0'*64,error='plan mismatch')
        saved=await call('native_signal_archive_apply',**args,plan_id=plan['plan_id'])
        assert saved['saved']
        updated=saved['revision']
        rows=await read(updated)
        uses=await coverage(updated)
        assert uses['counts']==dict(configured=1,disabled=2) and ids[2] not in uses['disabled_ids'],uses
        print('PASS trend coverage before and after',original['counts'],uses['counts'],flush=True)
        assert rows[0]==old[0] and all(x['enabled'] and x['template']==template for x in rows)
        assert [x['tracked_links'] for x in rows]==[x['tracked_links'] for x in old]
        noop=await call('native_signal_archive_plan',expected_revision=updated,targets=[target(x,True) for x in rows])
        assert not noop['changes']
        journal=await call('native_design_journal',expected_revision=updated)
        assert journal['entries'][0]['recorded']
        off=await call('native_signal_archive_plan',expected_revision=updated,targets=[target(rows[1],False)])
        assert off['signals'][0]['template']==template and not off['signals'][0]['enabled']
        restore=dict(expected_revision=updated,target_revision=rev)
        undo=await call('native_restore_plan',**restore)
        assert (await call('native_restore_apply',**restore,plan_id=undo['plan_id']))['switched']
        assert await read(rev)==old
        print('PASS archive assignment, flag, reopen, journal, no-op and restore')
req=request()
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        params={x['name']:x['id'] for x in verified['results'][1]['parameters']}
        ids=[params[k] for k in ('Level','Raw','Fault')]
        template=next(x['id'] for x in verified['results'][4] if x['kind']=='archive')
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
            asyncio.run(run(rev,ids,template,verified['results'][2]['id']))
