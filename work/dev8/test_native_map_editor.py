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
        args=dict(expected_revision=rev,include_types=True,limit=100)
        direct=await call('native_modbus_map',expected_revision=rev)
        assert direct['total']==direct['module_count']==0
        page=await call('native_modbus_map',**args)
        entries=list(page['items'])
        while page['more']:
            page=await call('native_modbus_map',**args,offset=len(entries))
            entries.extend(page['items'])
        assert len(entries)==page['module_type_count']>0 and all(x['kind']=='module_type' for x in entries)
        largest=max((x for x in entries if 0<x['explicit_fields_count']<x['channels']),key=lambda x:x['explicit_fields_count'])
        full=max((x for x in entries if x['explicit_fields_count']==x['channels']),key=lambda x:x['channels'])
        ready=await call('native_modbus_map',**args,module=full['id'])
        assert ready['passed'] and ready['accepted']==full['channels']
        print('PASS fully specified template',ready['accepted'],'channels',flush=True)
        await call('native_modbus_map',expected_revision=rev,module=largest['id'],error='excluded module type')
        result=await call('native_modbus_map',**args,module=largest['id'])
        assert result['accepted']+len(result['skipped'])==largest['channels'] and result['accepted']>0
        assert result['skipped'] and not result['passed'] and not result['complete']
        compare=await call('modbus_map_check',rows=result['channels'])
        assert compare==result['audit']
        print('PASS',len(entries),'module types, project modules',direct['total'],'partial template explicit and skipped',
              result['accepted'],len(result['skipped']),'same audit as supplied rows',flush=True)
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
