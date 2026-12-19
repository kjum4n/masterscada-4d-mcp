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
        args=dict(expected_revision=rev,screen=screen,template_owner=by_name['Сигнал_1_0']['owner'],
                  candidate_owner=by_name['Сигнал_2_0']['owner'])
        matched=await call('native_screen_pair_suggest',**args)
        assert matched['complete'] and matched['matched']==8,matched
        names=['Сигнал_1_0','Сигнал_1_1','Сигнал_1_2','Режим_1','СостояниеРМУ_1','РМУ_1','Пуск_1','Стоп_1']
        assert {(x['template'],x['candidate']) for x in matched['pairs']}=={
            (by_name[k]['widget'],by_name[k.replace('_1','_2',1)]['widget']) for k in names}
        assert (await call('native_screen_template_check',**args,pairs=matched['pairs']))['passed']
        print('PASS eight inferred pairs match independent widget roles',flush=True)
        start=by_name['Пуск_1']['widget']
        stop=by_name['Стоп_1']['widget']
        expected=dict(expected_revision=rev,screen=screen,ids=[start,stop])
        def move(x):return dict(items=[dict(id=start,kind='graphic',fields=dict(x=x))])
        touching=await call('native_screen_layout_review',**expected,batch=move(51))
        assert touching['clear'] and not touching['before_counts'] and len(touching['command_ids'])==2
        overlap=await call('native_screen_layout_review',**expected,batch=move(52))
        assert overlap['counts']==dict(command_overlap=1) and overlap['findings'][0]['area']==64
        outside=await call('native_screen_layout_review',**expected,batch=move(900))
        assert outside['findings'][0]['overflow']==dict(right=12)
        all_ids=sorted({r['widget'] for r in data['items']})
        current=await call('native_screen_layout_review',**dict(expected,ids=all_ids))
        assert current['selected']==26 and len(current['command_ids'])==10
        print('PASS preview touch, 1px command overlap, 12px clipping and 26 unchanged widgets',current['counts'],flush=True)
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
