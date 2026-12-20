import sys,os,tempfile,shutil,json,asyncio
from pathlib import Path
if not __debug__:raise RuntimeError('Tests require assertions')
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'work/dev8'),str(root/'outputs')]
import masterscada_mcp as ms
import client
s=ms.store
import demo_diagram as dg

def elements(nodes):
    for node in nodes:
        yield node
        yield from elements(node.get('children') or [])

async def run(rev,ids):
    async with client.connect() as (_,call):
        current=rev
        revisions=[rev]
        for program,field in zip(ids,['Contact','pt'],strict=True):
            old=(await call('native_read',expected_revision=current,program_id=program))['diagram']
            nodes=list(elements(old['nodes']))
            if field=='Contact':
                target=next(r for r in nodes if r.get('field')==field and r['value']=='None')['id']
                value='Inverse'
            else:
                target=next(pin['port']['id'] for n in nodes for pin in (n.get('ports') or []) if pin.get('field')==field)
                value='T#750ms'
            args=dict(expected_revision=current,program_id=program,target_id=target,value=value)
            plan=await call('native_edit_plan',**args)
            result=await call('native_edit_apply',**args,plan_id=plan['plan_id'])
            assert result['reopened']
            current=result['revision']
            revisions.append(current)
            print('PASS edited',field,value,flush=True)
        query=dict(expected_revision=current,program_ids=ids,depth=2,limit=1)
        first=await call('native_diagram_compare',**query)
        assert first['baseline']==rev and first['total']==2 and first['more'],first
        second=await call('native_diagram_compare',offset=1,**query)
        edits=first['changes']+second['changes']
        assert [r['kind'] for r in edits]==['element','block_pin'] and not second['more']
        assert [r['after']['value'] for r in edits]==['Inverse','T#750ms']
        print('PASS recursive LAD contact and FBD preset across two revisions',flush=True)
        for child,parent in zip(revisions[:0:-1],revisions[-2::-1]):
            undo=dict(expected_revision=child,target_revision=parent)
            plan=await call('native_restore_plan',**undo)
            assert (await call('native_restore_apply',**undo,plan_id=plan['plan_id']))['switched']
        print('PASS both diagrams rolled back',flush=True)

specs=[dg.Spec(**json.loads((Path(__file__).parent/file).read_bytes())['spec']) for file in ('lad_example.json','fbd_timers.json')]
req=dg.recipe(specs[0])
req['steps'].extend(dg.recipe(specs[1])['steps'][1:])
with s.editor_lock():
    src,base=s.checked('baseline')
    with s.stage_from(src,base['sha256']) as stage:
        s.invoke(stage.name,'apply',req)
        verified=s.invoke(stage.name,'verify',req)
        assert not verified['changed']
        ids=[verified['results'][i]['id'] for i in (2,4)]
        index=[dict(id=i,name=spec.name,language=spec.language,group_id=None) for i,spec in zip(ids,specs,strict=True)]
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
            receipt=json.dumps(dict(revision=rev,files={x:s.sha(stage/'Examples'/x) for x in s.FILES},parent=None,rows=index))
            for name in (rev+'.json','active.json'):(lab/'native'/name).write_text(receipt)
            asyncio.run(run(rev,ids))
