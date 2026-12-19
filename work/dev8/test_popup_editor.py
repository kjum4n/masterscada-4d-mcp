import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
async def run(rev,screen):
    async with client.connect(profile='review') as (_,call):
        found=await call('native_popup_routes',expected_revision=rev,limit=100)
        print('Popup declarations',found['counts'],flush=True)
        assert found['total']>0 and all(x['status']=='linked' for x in found['items'])
        rows=found['items']
        assert found['scope_counts']=={'external_library':found['total']}
        assert all(x['target_scope']=='external_library' for x in rows)
        local=await call('native_popup_routes',expected_revision=rev,source_scope='project')
        assert local['selected']==0 and local['total']==found['total']
        print('Library vs project',found['scope_counts'],local['selected'],flush=True)
        assert len({x['target'] for x in rows})>=2
        clicked=[r for r in rows if r['event_subtype']=='Click']
        assert clicked
        first=clicked[0]
        rule={k:first[k] for k in ('action','source','target')}
        filtered=await call('native_popup_routes',expected_revision=rev,target=first['target'],expected=[rule])
        assert filtered['expectations_met'] and all(x['target']==first['target'] for x in filtered['items'])
        rule['target']=next(x['target'] for x in rows if x['target']!=first['target'])
        bad=await call('native_popup_routes',expected_revision=rev,expected=[rule],limit=1)
        assert not bad['expectations_met'] and bad['checks'][0]['result']=='wrong_target' and bad['more']
        print('PASS stored events',len(clicked),'explicit clicks, targets',len({x['target'] for x in rows}),'mismatch detected',flush=True)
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
