"""Tests for generating a second panel without creating equipment."""
from pathlib import Path
from copy import deepcopy
import sys,asyncio
from xml.etree import ElementTree
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import logic_assets as a
def station(k):
    return dict(id=k,name='Pump'+str(k),owner='Station',parent=4,local=True,parameters=[
        dict(id=10*k,name='Rate',type='INT',value=str(k)),dict(id=10*k+1,name='Ready',type='BOOL',value='True')])
data=dict(template={'id':2},instances=[station(1),station(2),station(3)],truncated=False)
form=dict(owner='Station',screen=dict(name='Overview',title='Line A & B',columns=2,value='Rate',status='Ready',unit='m3'),instance_ids=[3,1])
def make(d,**opts):return a.panel_layout(d,a.eq.PanelQuery(**dict(form,**opts)))
layout,rows,owner=make(data)
assert owner==4 and [r['id'] for r in rows]==[3,1]
assert len(layout[1]['bindings'])==8 and all(b['source'][1]!='Pump2' for b in layout[1]['bindings'])
svg=a.eq.svg(layout,rows)
ElementTree.fromstring(svg)
assert 'Line A &amp; B' in svg and svg.index('Pump3')<svg.index('Pump1')
def reject(fn):
    try:fn()
    except (ValueError,a.n.ToolError):return
    raise AssertionError('invalid panel accepted')
for opts in [dict(instance_ids=[1,1]),dict(instance_ids=[9]),dict(owner='Other'),dict(screen=dict(form['screen'],value='Ready')),
             dict(screen=dict(form['screen'],status='Absent'))]:
    reject(lambda:make(data,**opts))
for update in [dict(local=False),dict(parent=7),dict(name='PUMP3')]:
    drift=deepcopy(data)
    drift['instances'][0].update(update)
    reject(lambda:make(drift))
async def main():
    async with connect(profile='objects') as (session,call):
        tools={t.name:t for t in (await session.list_tools()).tools}
        assert tools['native_equipment_panel_plan'].annotations.read_only_hint
        assert 'plan_id' in tools['native_equipment_panel_apply'].input_schema['required']
        await call('native_equipment_panel_plan',expected_revision='x',template_id=0,query=form,error='select a template')
    async with connect(profile='review') as (session,call):
        assert not any(t.name=='native_equipment_panel_apply' for t in (await session.list_tools()).tools)
if __name__=='__main__':
    asyncio.run(main())
    print('PASS ordered subset, layout, source types, owner IDs and stdio profile checks')
