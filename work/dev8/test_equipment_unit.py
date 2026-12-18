"""No editor required: nested layout, safe extension and equipment plans."""
from pathlib import Path
from copy import deepcopy
import asyncio,sys
from xml.etree import ElementTree
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import logic_assets as a
eq=a.eq
def reject(fn):
    try:fn()
    except (a.n.ToolError,ValueError):return
    raise AssertionError('unsafe input accepted')

def struct(name,field,t):return a.Shape(kind='STRUCT',name=name,fields=[a.Member(name=field,type=t)]).model_dump()
leaf=struct('Detail','Pressure','INT')
packet=struct('Packet','DataPart','Detail')
array=a.Shape(name='DataBuffer',kind='ARRAY',element='Packet',axes=[a.Axis(start=3,length=3)]).model_dump()
assert eq.evaluate([], [array,packet,leaf],[])==[leaf,packet,array]
reject(lambda:eq.evaluate([], [array,packet],[]))
reject(lambda:eq.evaluate([], [array,packet,struct('Detail','Loop','Packet')],[]))
types=deepcopy([leaf,packet,array])
for i,t in enumerate(types):
    t['id']=100+i
    (t['fields'] or t['axes'])[0]['id']=200+i
edit=dict(id=100,fields=[dict(name='Alarm',type='BOOL')],length=None)
size=dict(id=102,fields=[],length=8)
changed=deepcopy(types)
eq.evaluate(changed,[],[edit,size])
assert changed[2]['axes']==[dict(start=3,length=8,id=202)] and changed[0]['fields'][0]==leaf['fields'][0]|{'id':200}
for bad in [dict(size,length=3),dict(size,length=2),dict(edit,id=90),dict(edit,fields=[dict(name='pressure',type='REAL')]),
            dict(edit,fields=[dict(name='Loop',type='Packet')]),dict(edit,length=50)]:
    reject(lambda:eq.evaluate(deepcopy(types),[],[bad]))
def item(i):
    def param(name,key,t,v):return dict(id=key,name=name,type=t,value=v,sources=[],consumers=[],shape=None)
    return dict(name='Machine'+str(i),id=i,owner='ProductionLab',local=True,
                parameters=[param('State',10*i,'BOOL',str(i==1)),param('Amount',10*i+1,'INT',str(i+15))])
rows=[item(1),item(2)]
d=dict(types=types,template=item(7),instances=rows,catalog=[dict(id=7,name='Machine7',uses=2)],reserved=[t['name'] for t in types],truncated=False)
probe=a.Replay(struct_id=101,array_id=102,field='DataPart.Pressure',parameter='Amount',instance_ids=[1,2])
req,judge=a.recipe(d,probe)
body=req['steps'][-1]['unit']['body']
assert 'BufferData[5].Field0.Field0' in body and 'RecordData.Field0.Field0' in body and 'Pressure' not in str(req)
reject(lambda:a.recipe(d,probe.model_copy(update=dict(field='DataPart.Bogus'))))
config=eq.Panel(name='Overview',title='Lab <Area>',unit='kPa',columns=2,status='State',value='Amount')
spec=eq.PanelQuery(owner='ProductionLab',screen=config,instance_ids=[1,2])
layout,selected=eq.project_panel(d,spec)
assert len(layout[1]['bindings'])==8
for g in layout[0]['elements']:
    assert 0<=g['x']<=layout[0]['width']-g['width'] and 0<=g['y']<=layout[0]['height']-g['height']
svg=eq.svg(layout,rows);ElementTree.fromstring(svg)
assert '&lt;Area&gt;' in svg and '>16<' in svg and '>17<' in svg
cfg=a.Batch(owner='LocalUnit',screen=config,equipment=[eq.Device(name='Drive',values={'Amount':32})])
r,_=a.prepare(d,cfg)
assert r['presets'][0][0]['value']=='32' and len(r['panel'][1]['bindings'])==4
reject(lambda:a.prepare(d,a.Batch(owner='LocalUnit',equipment=[eq.Device(name='Drive',values={'State':2})])))
reject(lambda:eq.project_panel(d,spec.model_copy(update={'instance_ids':[1,1]})))
raw,_=a.prepare(d,a.Batch(extensions=[a.Extension(**edit),a.Extension(**size)]))
new=deepcopy(d);new['types']=changed
new['types'][0]['fields'][-1]['id']=888
receipt=dict(template=7,types=[],created=[])
a.verify(d,raw,receipt,new)
new['types'][0]['fields'][0]['id']=992
reject(lambda:a.verify(d,raw,receipt,new))
req,judge=eq.fixture(rows,spec)
assert [step['op'] for step in req['steps']][-2:]==['startup','structured']
trace=[dict(ScanNo=i,ReadSetting0=16,ReadSetting1=17,ReadEnabled0=True,ReadEnabled1=False) for i in (30,40,50)]
assert judge(trace)['passed_count']==12 and not judge(trace[:2])['passed']
async def main():
    async with connect() as (s,c):
        await c('native_equipment_test',query=spec.model_dump(),expected_revision='x',template_id=7,error='Runtime disabled')
asyncio.run(main())
print('PASS: nested type order, cycles, expansion, stable IDs, fleet, SVG, probe limits')
