import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
import periods
async def run(rev,info):
    async with client.connect() as (_,call):
        ids=[r['id'] for r in info['reports']]
        res=await call('native_archive_coverage',expected_revision=rev,reports=ids)
        assert len(res['consumers'])==len(ids)==2,res['counts']
        assert res['counts']==dict(configured=2) and len(res['signals'])==1,res
        signal=res['signals'][0]
        assert signal['id']==info['reports'][0]['parameter'] and signal['template']==info['template']
        assert not signal['local_template']
        assert res['all_inputs_planned'] and res['runtime_batches']==[dict(expected=[dict(id=signal['id'],type=signal['type'])])]
        print('PASS two reports, one Runtime check input',signal['type'],flush=True)
        restricted=dict(id=signal['id'],expected_enabled=True,expected_template=signal['template'],enabled=False)
        await call('native_signal_archive_plan',expected_revision=rev,targets=[restricted],error='external archive template')
        print('PASS two reports, one archive source, shared system template protected')
forms=[dict(name=name,title=name,unit='m',metric='mean',kind=kind,
            start='2024-01-01T00:00:00',end=end)
        for name,kind,end in [('Daily','day','2024-01-02T00:00:00'),('Monthly','month','2024-02-01T00:00:00')]]
req=periods.fixture(forms)
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        ids=verified['results'][2]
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
