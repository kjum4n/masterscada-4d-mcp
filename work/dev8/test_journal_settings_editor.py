import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
from test_pen_editor import request
async def run(rev,journal,screen):
    async with client.connect(profile='design') as (_,call):
        async def read(version):
            return (await call('native_design_read',expected_revision=version,ids=[journal]))['items'][0]
        before=await read(rev)
        assert screen in before['path']
        check=await call('native_journal_review',expected_revision=rev,ids=[journal],expected_mode='current')
        row=check['items'][0]
        print('Original',row['archive_mode'],row['configured_scope'],row['issues'],flush=True)
        assert row['archive_mode']=='archive' and row['configured_scope']=='owner_subtree'
        assert row['issues']==['mode_mismatch']
        fields=['show_list','show_tree','autoscroll','show_scrollbar','show_selection']
        assert set(fields)<=set(before['editable'])
        edits={k:not before['values'][k] for k in fields}
        args=dict(expected_revision=rev,batch=dict(items=[dict(id=journal,kind='journal',fields=edits)]))
        plan=await call('native_design_plan',**args)
        assert not plan['saved'] and len(plan['changes'])==len(fields)
        saved=await call('native_design_apply',**args,plan_id=plan['plan_id'])
        assert saved['saved'] and saved['verified']
        child=saved['revision']
        after=await read(child)
        assert after==dict(before,values=dict(before['values'],**edits))
        issue=await call('native_journal_review',expected_revision=child,ids=[journal],expected_mode='archive')
        assert issue['items'][0]['issues']==['message_list_hidden']
        assert not (await call('native_design_plan',**dict(args,expected_revision=child)))['changes']
        print('PASS journal display edits, reopen, links, hidden list and no-op',flush=True)
        args=dict(expected_revision=child,target_revision=rev)
        restore=await call('native_restore_plan',**args)
        assert (await call('native_restore_apply',**args,plan_id=restore['plan_id']))['switched']
        assert await read(rev)==before
        print('PASS journal restore',flush=True)

req=request(True)
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        journal=next(x['id'] for x in verified['results'][4] if x['kind']=='journal')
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
            asyncio.run(run(rev,journal,verified['results'][2]['id']))
