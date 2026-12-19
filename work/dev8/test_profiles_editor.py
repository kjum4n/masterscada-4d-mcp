"""Check LAD and FBD through the offline logic profile on a disposable SDK copy."""
import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store

async def run():
    async with client.connect(profile='logic') as (_,call):
        examples=(await call('demo_diagram_catalog'))['examples']
        rev=(await call('demo_status'))['revision']
        assert rev=='baseline'
        for case in ['lad_blocks','fbd_counters']:
            spec=examples[case]['spec']
            name='demo_'+spec['language'].lower()+'_plan'
            plan=await call(name,spec=spec,expected_revision=rev)
            assert plan['operation']=='create'
            saved=await call('demo_diagram_apply',spec=spec,expected_revision=rev,plan_id=plan['plan_id'])
            assert saved['status']=='created'
            rev=saved['revision']
            args=dict(expected_revision=rev,owner=spec['owner'])
            assert (await call('demo_diagram_inspect',**args))['content_id']==plan['content_id']
            opened=await call('demo_diagram_verify',**args)
            assert opened['status']=='verified' and opened['content_id']==plan['content_id']
            assert (await call(name,expected_revision=rev,spec=spec))['operation']=='unchanged'
            undo=await call('demo_rollback',expected_revision=rev)
            back=await call('demo_rollback',expected_revision=rev,dry_run=False,expected_restore_sha256=undo['restore_sha256'])
            assert back['status']=='restored'
            rev=back['revision']
            assert (await call('demo_diagram_inspect',expected_revision=rev))['programs']==[]
            print('PASS logic',case,'save, SDK readback, no-op and rollback',flush=True)

if __name__=='__main__':
    s.checked('baseline')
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
        shutil.copytree(s.lab/'baseline',lab/'baseline')
        shutil.copyfile(s.lab/'baseline.sha256',lab/'baseline.sha256')
        (lab/'archives').mkdir()
        (lab/'user').mkdir()
        (lab/'jobs').mkdir()
        (lab/'current.txt').write_text('baseline')
        for name in ('lad_example','fbd_example','fbd_edit','lad_edit','fbd_timers','fbd_counters','lad_blocks'):
            file=root/'work/dev8'/(name+'.json')
            assert file.resolve()==file and file.stat().st_nlink==1
            shutil.copyfile(file,lab.parent/file.name)
        asyncio.run(run())
