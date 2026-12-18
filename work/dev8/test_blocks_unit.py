"""Offline block preset, conversion, patch, port and regression tests."""
import json,sys
from pathlib import Path
from xml.etree import ElementTree as ET
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parents[1]/'outputs'))
import demo_diagram as d

def reject(fn):
    try:fn()
    except (ValueError,d.ToolError):return
    raise AssertionError('accepted invalid change')

examples=d.catalog()['examples']
for lang in ('FBD','LAD'):
    for kind in d.GATES:
        if not d.family(kind):continue
        b=d.Block(name='UnitA',type=kind,pv=3 if kind in d.COUNTERS else None,pt_ms=500 if kind in d.TIMERS else None)
        spec=d.one_block(lang,'ObjectA','LogicA',b)
        assert len(spec.wires)==len(d.GATES[kind])+len(d.OUT[kind])
        ET.fromstring(d.preview(spec)['svg'])
        for other in d.family(kind):
            new=d.patch(spec,[d.Change(name=b.name,type=other)])
            assert new.blocks[0].type==other
            assert d.signature(spec)==d.signature(new) and d.partial(spec,new)
            assert spec.blocks[0].type==kind
        for bad in (0,False,-1,32768,1.5):
            reject(lambda:d.Change(name='UnitA',pv=bad))
for k,file in [('fbd_timers','pulse'),('fbd_counters','count'),('lad_blocks','lad')]:
    spec=d.Spec.model_validate(examples[k]['spec'])
    edit=json.loads((here/('patch_'+file+'.json')).read_bytes())
    ops=[d.Change.model_validate(x) for x in edit['edits']]
    new=d.patch(spec,ops)
    assert d.patch(new,ops)==new and new!=spec
    assert d.signature(spec)==d.signature(new)
    d.recipe(new,frames=[d.st.Frame.model_validate(f) for f in edit['frames']])
    reject(lambda:d.patch(spec,ops*2))
    reject(lambda:d.patch(spec,[]))
    reject(lambda:d.patch(spec,[d.Change(name='BadName',pv=3)]))
c=d.Spec.model_validate(examples['fbd_counters']['spec'])
assert d.numeric_outputs(c)=={'Balance','UpCount','DownCount'}
for edits in [dict(name='UpA',pt_ms=10),dict(name='UpA',type='TON'),dict(name='UpA',inputs={'CU':'UpA.CV'}),
              dict(name='UpA',inputs={'CU':'UpA.Q'}),dict(name='UpA',inputs={'Invalid':'Pulse'}),dict(name='UpA')]:
    reject(lambda:d.patch(c,[d.Change(**edits)]))
reject(lambda:d.recipe(c,frames=[d.st.Frame(scan=35,expect={'UpCount':False})]))
frame=d.st.Frame(scan=35,expect={'UpCount':1})
sample=dict(ScanNo=35,UpCount=True,Pulse=False,Back=False,ClearCmd=False,LoadCmd=False)
assert not d.evaluate(c,[frame],[sample])['passed']
sample['UpCount']=1
assert d.evaluate(c,[frame],[sample])['passed']
x=d.patch(c,[d.Change(name='UpA',inputs={'CU':'Back'})])
assert d.describe_blocks(x)[0]['inputs']['CU']=='Back'
assert d.describe_blocks(c)[0]['inputs']['CU']=='Pulse'
print('PASS presets, typed counter outputs, patch validation and port mappings')
