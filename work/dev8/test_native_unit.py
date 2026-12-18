"""Synthetic diagrams only. No installed editor, plant project or connected host required."""
import sys,asyncio,copy,json
from pathlib import Path
from client import connect
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parents[1]/'outputs'))
import native_program as n

def reject(fn):
    try:fn()
    except n.ToolError:return
    raise AssertionError('expected rejection')

prefix='MasterSCADA.Program.'
def pin(i,name,field=None,value=None,free=False):
    return dict(port=dict(id=i,name=name),field=field,value=value,free=free)
node=dict(id=5,kind=prefix+'POUTypeUsage',type='DIV',children=None,ports=[
    pin(6,'En',value='True',free=True),pin(7,'EnO'),pin(8,'IN1'),pin(9,'IN2','constant','500',True),pin(10,'Q')])
out=dict(id=12,access='Output',type='LREAL')
graph=dict(language='FBD',nodes=[node],pins=[out],targets=[9],edges=[
    dict(source=dict(id=11,type='LINT'),target=dict(id=8),modifier=''),
    dict(source=dict(id=10),target=out,modifier=None)])
for bad in ['0','-1','1.2','001','600001','1\n','abc','None','']:
    reject(lambda:n.changes(graph,9,bad))
reject(lambda:n.changes(graph,8,'200'))
delta,new=n.changes(graph,9,'1000')
assert delta['expected']=='500' and new!=graph and node['ports'][3]['value']=='500'
req,judge=n.fixture(new)
assert req['steps'][-1]['graph']['blocks'][0]['constant']=='1000'
assert not judge([])['passed']
assert judge([dict(ScanNo=s,InputA=v,OutputQ=v/1000) for s,v in [(40,0),(60,8000),(80,24000),(100,4000)]])['passed']
for name,value,bad in [('pv','12','32768'),('pt','T#500ms','T#600001ms')]:
    g=copy.deepcopy(graph)
    g['nodes'][0]['ports'][3]['field']=name
    assert n.changes(g,9,value)[0]['value']==value
    reject(lambda:n.changes(g,9,bad))
for k in ['unknown','script','TON']:
    g=copy.deepcopy(graph)
    g['nodes'][0]['type']=k
    reject(lambda:n.fixture(g))
g=copy.deepcopy(graph)
g['edges'][0]['modifier']='Inverse'
reject(lambda:n.fixture(g))
ld=dict(language='LAD',edges=[],targets=[2,3],pins=[dict(id=4,type='BOOL',access='Input'),dict(id=5,type='BOOL',access='Output')],
    nodes=[dict(id=1,kind=prefix+'PowerLine',ports=None,children=[
       dict(id=i,kind=prefix+k,field=k,reference=i+2,value='None',ports=None,children=None) for i,k in [(2,'Contact'),(3,'Coil')]])])
reject(lambda:n.changes(ld,2,'Set'))
for i in (2,3):
    delta,edited=n.changes(ld,i,'Inverse')
    req,judge=n.fixture(edited)
    assert judge([dict(ScanNo=s,InputA=v,OutputQ=not v) for s,v in [(40,False),(60,True),(80,False),(100,True)]])['passed']
    assert not judge([])['passed']
reject(lambda:n.directory('../escape'))
async def test():
    async with connect() as (session,call):
        await call('native_programs',error='stage a trusted')
        await call('native_programs',limit=101,error='pagination')
        await call('native_logic_test',expected_revision='0'*32,program_id=1,error='Runtime disabled')
asyncio.run(test())
print('PASS: native offline bounds, diagram changes, replay checks and opt-in via stdio')