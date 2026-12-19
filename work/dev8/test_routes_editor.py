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
        data=await call('native_screen_bindings',expected_revision=rev,screen=screen,limit=100)
        print(data['counts'],len(data['issues']),flush=True)
        assert data['counts']==dict(display=16,command=10)
        by_name={r['name']:r for r in data['items']}
        for i in (1,2):
            for name in ('Пуск','Стоп'):
                item=by_name[name+'_'+str(i)]
                assert item['direction']=='command' and item['property']=='Designer.Layout.IsChecked' and item['signal_name']==name
            output=by_name['Сигнал_'+str(i)+'_0']
            assert output['direction']=='display' and output['property']=='Designer.Layer.IsVisible' and output['signal_name']=='УпрВыход'
        rules=[{k:r[k] for k in ('direction','signal','widget','property','terminal')} for r in data['items'] if r['direction'] in ('command','display') and r['property']]
        assert len(rules)>5
        check=await call('native_screen_bindings',expected_revision=rev,screen=screen,expected=rules)
        assert check['passed'],check['issues']
        start=by_name['Пуск_1']
        rule=next(x for x in rules if x['widget']==start['widget'])
        rule['signal']=by_name['Стоп_1']['signal']
        check=await call('native_screen_bindings',expected_revision=rev,screen=screen,expected=rules,limit=1)
        assert not check['passed'] and check['issues'][0]['code']=='wrong_signal'
        print('PASS',len(rules),'routes',flush=True)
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
            shutil.copytree(s.lab/'bin/fb_x64',lab/'bin/fb_x64')
            (lab/'jobs').mkdir()
            (lab/'current.txt').write_text('baseline')
            rev=stage.name
            folder=lab/'native'/rev/'Examples'
            shutil.copytree(stage/'Examples',folder)
            receipt=json.dumps(dict(revision=rev,files={x:s.sha(stage/'Examples'/x) for x in s.FILES},parent=None,rows=[]))
            for name in (rev+'.json','active.json'):(lab/'native'/name).write_text(receipt)
            asyncio.run(run(rev,screen))
