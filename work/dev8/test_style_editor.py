import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
from test_pen_editor import request
async def run(rev,trend,screen):
    async with client.connect() as (_,call):
        async def read(version):
            return (await call('native_trend_pens',expected_revision=version,trend=trend))['items']
        async def apply(version,batch):
            key=await call('native_design_plan',expected_revision=version,batch=batch)
            return (await call('native_design_apply',expected_revision=version,batch=batch,plan_id=key['plan_id']))['revision']
        original=await read(rev)
        review=await call('native_trend_review',expected_revision=rev,trend=trend,screen=screen)
        status=sorted(x['archive'] for x in review['pens'])
        print('Archive statuses',status,flush=True)
        assert status==['configured','disabled','disabled']
        assert not any(x['code']=='reference_count_mismatch' for x in review['findings'])
        a,b,c=[x['id'] for x in original]
        style=dict(thickness=4,point_size=6)
        first=await apply(rev,dict(items=[dict(id=a,kind='pen',fields=style)]))
        before=await read(first)
        args=dict(trend=trend,pen=a,targets=[b,c],fields=list(style))
        preview=await call('native_pen_style_preview',expected_revision=first,**args)
        assert preview['valid'] and preview['batch'] and preview['style']==style,preview
        assert not preview['confirmations']
        print('PASS pen style preview',len(preview['changes']),flush=True)
        child=await apply(first,preview['batch'])
        after=await read(child)
        assert after[0]==before[0]
        assert all(y==dict(x,values=dict(x['values'],**style)) for x,y in zip(before[1:],after[1:]))
        repeat=await call('native_pen_style_preview',expected_revision=child,**args)
        assert not repeat['changes'] and repeat['batch'] is None
        await call('native_restore_plan',expected_revision=child,target_revision=rev,error='direct parent or child')
        for active,parent,expected in [(child,first,before),(first,rev,original)]:
            restore=dict(expected_revision=active,target_revision=parent)
            token=await call('native_restore_plan',**restore)
            assert (await call('native_restore_apply',**restore,plan_id=token['plan_id']))['switched']
            assert await read(parent)==expected
        print('PASS appearance transferred, sources and other settings intact, no-op and undo')

req=request(True)
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        trend=next(x['id'] for x in verified['results'][4] if x['kind']=='trend')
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
            asyncio.run(run(rev,trend,verified['results'][2]['id']))
