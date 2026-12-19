"""No editor or Runtime needed. Exercise validation, recipes, SVG and stdio."""
import asyncio,copy,sys
from pathlib import Path
from xml.etree import ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
from client import connect
import demo_diagram as dg

def reject(fn):
    try:fn()
    except (ValueError,dg.ToolError):return
    raise AssertionError('invalid diagram accepted')

data=dg.catalog()['examples']
for variant,d in data.items():
    spec=dg.Spec.model_validate(d['spec'])
    frames=[dg.st.Frame.model_validate(f) for f in d['frames']]
    pending=dg.recipe(spec)
    assert [s['op'] for s in pending['steps']]==['isolate_example','object','graph']
    test=dg.recipe(spec,frames=frames)
    assert test['steps'][-1]==pending['steps'][-1]
    assert 'ScanNo' in test['steps'][2]['unit']['body']
    assert all(out not in test['steps'][2]['unit']['body'] for out in spec.outputs)
    row={};rows=[]
    for f in frames:
        if not row:row=dict.fromkeys(spec.inputs,False)
        row.update(f.inputs)
        rows.append(dict(row,ScanNo=f.scan,**f.expect))
    assert dg.evaluate(spec,frames,rows)['passed']
    assert not dg.evaluate(spec,frames,[])['passed']
    at=next(i for i,f in enumerate(frames) if f.expect)
    rows[at][spec.inputs[0]]=not rows[at][spec.inputs[0]]
    assert not dg.evaluate(spec,frames,rows)['passed']
    reject(lambda:dg.recipe(spec,frames=frames+frames))
    reject(lambda:dg.recipe(spec,frames=[dg.st.Frame(scan=26,expect={spec.outputs[0]:1})]))
    view=dg.preview(spec)
    assert ET.fromstring(view['svg']).tag=='{http://www.w3.org/2000/svg}svg'
    record=dict(diagram_spec=spec.model_dump(exclude_none=True),content_id=view['content_id'],parent='baseline')
    history={'one':record,'undo':dict(restored_from='baseline',parent='one')}
    assert dg.known(history,'one')[spec.owner.upper()]==spec
    assert not dg.known(history,'undo')
    record['content_id']='0'*64
    reject(lambda:dg.known(history,'one'))

def invalid(lang,fn):
    spec=copy.deepcopy(data[lang]['spec'])
    fn(spec)
    reject(lambda:dg.recipe(dg.Spec.model_validate(spec)))

for fun in [
    lambda s:s['wires'].pop(),
    lambda s:s['wires'].append(s['wires'][0]),
    lambda s:s['wires'][0].update(source='Permit.Q'),
    lambda s:s['wires'][0].update(source='SystemRoot.Other'),
    lambda s:s['wires'][0].update(target='AnyStart.Q'),
    lambda s:s['blocks'][0].update(type='arbitrary'),
    lambda s:s['blocks'][0].update(x=520,y=160),
    lambda s:s['blocks'][0].update(pt_ms=70),
    lambda s:s['blocks'][0].update(type='TON'),
    lambda s:s.update(owner='VectorDriver'),
    lambda s:s.update(name='Other<text>'),
    lambda s:s['inputs'].append('starta')]:
    invalid('fbd',fun)
for fun in [
    lambda s:s['rungs'][0].update(coil='StartA'),
    lambda s:s['rungs'][0].update(mode='Unknown'),
    lambda s:s['rungs'][0]['parts'][0].update(branches=[[],[]]),
    lambda s:s['rungs'][0]['parts'][1].update(variable='NoSuchPin'),
    lambda s:s['rungs'].append(s['rungs'][0]),
    lambda s:s.update(blocks=data['fbd']['spec']['blocks'])]:
    invalid('lad',fun)
invalid('fbd_timers',lambda s:s['blocks'][2].update(pt_ms=0))

async def check():
    async with connect() as (session,call):
        assert len((await session.list_tools()).tools)==208
        assert (await call('demo_diagram_catalog'))['examples']==data
        for d in data.values():
            result=await call('demo_diagram_preview',spec=d['spec'])
            ET.fromstring(result['svg'])
        await call('demo_lad_plan',expected_revision='baseline',spec=data['fbd']['spec'],error='Expected LAD')
        await call('demo_diagram_test',expected_revision='baseline',owner='RelayTest',frames=data['lad']['frames'],error='Runtime disabled')
asyncio.run(check())
print('PASS native diagram recipes, graph guards, ladder branches, input checks, SVG and MCP')
