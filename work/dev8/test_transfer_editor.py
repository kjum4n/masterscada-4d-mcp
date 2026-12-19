import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
async def run(rev,ids):
    async with client.connect() as (_,call):
        src,dst=ids
        sel=dict(source=src,targets=[dst],selection=dict(captions=['Title']))
        async def links(which,revision=rev):
            data=await call('native_report_reference_check',expected_revision=revision,report=which)
            assert not data['issues'] and data['uses'],data
            return data['uses']
        preview=await call('native_report_template_preview',expected_revision=rev,**sel)
        assert not preview['blocked'] and preview['batch'],preview
        print('Compatible',preview['targets'],flush=True)
        source_links=await links(src)
        original=await links(dst)
        assert source_links!=original and original[0]['signal']
        print('Distinct signals verified',flush=True)
        spec=dict(expected_revision=rev,batch=preview['batch'])
        plan=await call('native_report_batch_plan',**spec)
        assert plan['verified'] and plan['changed']==1 and not plan['saved']
        saved=await call('native_report_batch_apply',**spec,plan_id=plan['plan_id'])
        assert saved['saved'] and saved['bindings_unchanged']
        updated=saved['revision']
        assert await links(dst,updated)==original
        again=await call('native_report_template_preview',expected_revision=updated,**sel)
        assert again['batch'] is None and again['targets'][0]['state']=='unchanged'
        restore=dict(expected_revision=updated,target_revision=rev)
        undo=await call('native_restore_plan',**restore)
        assert (await call('native_restore_apply',**restore,plan_id=undo['plan_id']))['switched']
        assert await links(dst)==original
        print('PASS SDK report template, stdio preview, verified plan, apply, recheck, unchanged signal and undo')
req=dict(steps=[dict(op='isolate_example'),dict(op='object',name='Bench',parent=[],
    parameters=[dict(name=k,type='REAL',value='0') for k in ('LevelA','LevelB')])])
for k in ('A','B'):
    req['steps'].append(dict(op='report',parent=['Bench'],name='Readings'+k,
        sheet=dict(title='Readings '+k,subtitle='Test',rows=[dict(source=['Bench','Level'+k],label='Level',unit='m',decimals=2)])))
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        ids=[x['report']['id'] for x in verified['results'][2:]]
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
