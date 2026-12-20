"""Match native diagrams by IDs and compare wire multiplicity independently of edge IDs."""
import sys,asyncio
from copy import deepcopy
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import native_inspect as i

a=dict(id=1,name='Timer',language='FBD',nodes=[dict(id=2,type='TON',x=3,y=5,
       ports=[dict(port=dict(id=3,name='PT'),field='pt',value='T#500ms')])],
       pins=[dict(id=9,name='Ready')],edges=[dict(id=4,source=dict(id=8),target=dict(id=9))])
b=deepcopy(a)
def compare():return i.diagram_delta(a,b)
b['edges'][0]['id']=77
assert compare()['changed']==0
b['nodes'][0]['x']+=20
assert compare()['layout_only']
b['nodes'][0]['ports'][0]['value']='T#750ms'
assert compare()['counts']==dict(position=1,block_pin=1) and not compare()['layout_only']
b['edges']+=[dict(b['edges'][0])]
assert compare()['changes'][-1]['before']==1 and compare()['changes'][-1]['after']==2
b['edges'][0]['target']=dict(id=10)
assert compare()['counts']['wire']==1
b['edges'][0]['target']=None
assert compare()['broken_after']==1
a=dict(id=1,language='LAD',nodes=[dict(id=2,children=[dict(id=3,children=[dict(id=4,value='None'),dict(id=5)])])],
       pins=[],edges=[])
b=deepcopy(a)
arm=b['nodes'][0]['children'][0]['children']
arm[0]['value']='Inverse'
assert compare()['changes'][0]['fields']==['value']
arm.reverse()
assert compare()['counts']=={'element':2} and not compare()['layout_only']
async def run():
    async with connect(profile='logic') as (_,call):
        await call('native_diagram_compare',expected_revision='test',program_ids=[1],limit=51,error='diagram page')
asyncio.run(run())
print('PASS diagram IDs, nested order, contact, timer, broken pins, duplicate wiring and stdio')
