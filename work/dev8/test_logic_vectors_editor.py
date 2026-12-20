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
        for i,program in enumerate(ids):
            args=dict(expected_revision=rev,program_id=program)
            table=await call('native_logic_vectors',**args)
            assert table['feedback']==(i==0) and len(table['vectors'])==(16 if i==0 else 8)
            for vector in table['vectors']:
                inputs={r['name']:vector['inputs'][r['alias']] for r in table['input_pins']}
                expected=(inputs['StartA'] or inputs['StartB'] or bool(vector['previous'])) and not inputs['Fault']
                assert vector['expected']==expected
            print('PASS truth table',table['language'],len(table['vectors']),flush=True)
            from xml.etree.ElementTree import fromstring
            low=dict.fromkeys([p['alias'] for p in table['input_pins']],False)
            trace=await call('native_logic_trace',**args,inputs=low,previous=True if i==0 else None,svg=True)
            assert trace['result']==(i==0) and trace['steps'][-1]['result']==trace['result']
            assert fromstring(trace['svg']).tag.endswith('svg')
            assert any(s['kind']==('merge' if i==0 else 'gate') for s in trace['steps'])
            print('PASS logic trace',trace['language'],trace['result'],len(trace['steps']),flush=True)
            if '--runtime' in sys.argv:
                proof=await call('native_logic_test',**args,exhaustive=True)
                out=proof['runtime']
                assert proof['compiled'] and not proof['source_project_executed'] and out['stopped'] and not out['tag_writes']
                assert out['passed'] and out['passed_count']==table['checks'],out
                observed=[x['actual'] for x in out['checks'] if x['scan']==trace['check_scan']]
                assert observed==[trace['result']]
                print('PASS exhaustive isolated Runtime',table['language'],out['passed_count'],flush=True)
        result=await call('native_logic_compare',expected_revision=rev,left_program=ids[0],right_program=ids[1])
        assert result['cases']==16 and result['differing']==1 and result['true_to_false']==1
        example=result['differences'][0]
        assert example['previous'] and not any(example['inputs'].values())
        print('PASS differing prior coil, starts and fault all off',flush=True)
        lad=(await call('native_read',expected_revision=rev,program_id=ids[0]))['diagram']
        inverse=next(x for x in elements(lad['nodes']) if x.get('field')=='Contact' and x.get('value')=='Inverse')
        args=dict(expected_revision=rev,program_id=ids[0],target_id=inverse['id'],value='None')
        plan=await call('native_edit_plan',**args)
        child=(await call('native_edit_apply',**args,plan_id=plan['plan_id']))['revision']
        change=await call('native_logic_compare',expected_revision=child,left_program=ids[0],right_program=ids[0],depth=1)
        assert change['differing']==14 and change['true_to_false']==change['false_to_true']==7,change
        undo=dict(expected_revision=child,target_revision=rev)
        plan=await call('native_restore_plan',**undo)
        assert (await call('native_restore_apply',**undo,plan_id=plan['plan_id']))['switched']
        print('PASS inverted fault contact changed 14/16 transitions, restored original',flush=True)

specs=[dg.Spec(**json.loads((Path(__file__).parent/file).read_bytes())['spec']) for file in ('lad_example.json','fbd_example.json')]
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
            if '--runtime' in sys.argv:
                shutil.copytree(s.lab/'baseline',lab/'baseline')
                shutil.copyfile(s.lab/'baseline.sha256',lab/'baseline.sha256')
            (lab/'user').mkdir()
            (lab/'jobs').mkdir()
            (lab/'current.txt').write_text('baseline')
            rev=stage.name
            folder=lab/'native'/rev/'Examples'
            shutil.copytree(stage/'Examples',folder)
            receipt=json.dumps(dict(revision=rev,files={x:s.sha(stage/'Examples'/x) for x in s.FILES},parent=None,rows=index))
            for name in (rev+'.json','active.json'):(lab/'native'/name).write_text(receipt)
            asyncio.run(run(rev,ids))
