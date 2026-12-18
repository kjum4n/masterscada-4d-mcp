"""Offline comparison and graph validation, synthetic structure only."""
from pathlib import Path
import sys,asyncio,copy
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_topology as t
n=t.n
P=t.P

def reject(f):
    try:f()
    except (n.ToolError,ValueError):return
    raise AssertionError('unsafe edit accepted')

def port(i,name,typ,access):
    return dict(id=i,name=name,key=name,type=typ,access=access)
def node(i,kind):
    return dict(id=i,kind=P+kind,children=[],ports=[],name='N'+str(i),reference=None,template=None,
                type=kind,field=None,value=None,SiblingIndex=i,x=i*200,y=10)
def block(i,typ):
    b=node(i,'POUTypeUsage')
    b.update(reference=1000+i,template=1000+i,type=typ)
    for k,key in enumerate(['IN1','IN2','Q','En','EnO']):
        value=['', '2', '', 'True','True'][k]
        b['ports'].append(dict(port=port(i*10+k,key,'BOOL' if k>2 else 'ANY_NUM','Output' if k in (2,4) else 'Input'),
            free=k in (1,3),field='constant' if k==1 else None,value=value or None))
    return b
def wire(i,a,b):
    return dict(id=i,source=a,target=b,modifier=None)
def pp(b,i):
    return b['ports'][i]['port']
def program(lang,pins,nodes,edges):
    return dict(id=100,name='Test',language=lang,editable=True,pins=pins,nodes=nodes,edges=edges)
def patch(op,target,**kw):return t.Patch(program_id=100,op=op,target=target,**kw)
def verify(a,b,ops):
    group=t.fields(ops)[100]
    plan=(t.validate_lad if a['language']=='LAD' else t.validate_fbd)(a,group)
    return t.verify(a,b,group,plan)

a=port(1,'A','LINT','Input');q=port(2,'Result','LREAL','Output')
x=block(3,'DIV');y=block(4,'ADD')
head=wire(7,a,pp(x,0))
old=program('FBD',[a,q],[x],[head,wire(8,pp(x,2),q)])
mid=program('FBD',[a,q],[x,y],[head,wire(9,pp(x,2),pp(y,0)),wire(10,pp(y,2),q)])
end=program('FBD',[a,q],[x,y],[wire(11,pp(y,2),pp(x,0)),wire(12,a,pp(y,0)),wire(13,pp(x,2),q)])
add=[patch('insert_block',8,x=800,y=10,block='ADD',constant=2)]
swap=[patch('rewire',7,source=42),patch('rewire',9,source=1),patch('rewire',10,source=32)]
assert verify(old,mid,add)['preserved_wires']==1
assert verify(mid,end,swap)['preserved_nodes']==2
last=program('FBD',[a,q],[x],[wire(14,a,pp(x,0)),end['edges'][2]])
assert verify(end,last,[patch('remove_block',4)])['removed']==[4]
reject(lambda:t.fields(swap+swap))
reject(lambda:t.fields([patch('insert_block',8,block='DIV')]))
reject(lambda:t.validate_fbd(mid,swap[:1]))
reject(lambda:t.validate_fbd(mid,[patch('rewire',7,source=999)]))
reject(lambda:t.validate_fbd(old,[patch('insert_block',8,x=600,y=10,block='DIV',constant=2)]))
reject(lambda:t.validate_fbd(old,[patch('insert_block',8,x=800,y=10,block='NOT')]))
reject(lambda:t.validate_fbd(old,[patch('remove_block',2)]))
for key,value in [('x',101),('y',102),('reference',7),('type','MUL')]:
    bad=copy.deepcopy(mid);bad['nodes'][0][key]=value
    reject(lambda:verify(old,bad,add))
bad=copy.deepcopy(mid);bad['edges'][0]['id']=23
reject(lambda:verify(old,bad,add))
bad=copy.deepcopy(mid);bad['edges'][-1]['modifier']='Inverse'
reject(lambda:verify(old,bad,add))
bad=copy.deepcopy(mid);bad['nodes'][1]['ports'][1]['value']='3'
reject(lambda:verify(old,bad,add))
for d,expected in [(mid,[2,4002,12002,2002]),(end,[1,4001,12001,2001])]:
    req,judge=n.fixture(d)
    assert judge([dict(ScanNo=40+j*20,InputA=v,OutputQ=expected[j]) for j,v in enumerate([0,8000,24000,4000])])['passed']
    assert not judge([])['passed']

pins=[port(i,k,'BOOL','Output' if i==3 else 'Input') for i,k in enumerate(['A','B','Q'],1)]
def device(i,ref):
    c=node(i,'Coil' if ref==3 else 'Contact')
    c.update(reference=ref,template=ref,value='None')
    return c
def ladder(*parts):
    line=node(6,'PowerLine');line['children']=list(parts)
    return program('LAD',pins,[line],[])
l1=ladder(device(7,1),device(9,3))
l2=ladder(device(7,1),device(8,2),device(9,3))
l3=ladder(device(7,2),device(8,1),device(9,3))
ins=[patch('insert_contact',9,source=2,mode='None')]
assert verify(l1,l2,ins)['added']==[8]
assert verify(l2,l3,[patch('rebind',7,source=2),patch('rebind',8,source=1)])['rebound']==[7,8]
assert verify(l2,l1,[patch('remove_contact',8)])['removed']==[8]
reject(lambda:t.validate_lad(l1,[patch('remove_contact',7)]))
reject(lambda:t.validate_lad(l2,[patch('rebind',7,source=3)]))
bad=copy.deepcopy(l2);bad['nodes'][0]['children'].reverse()
reject(lambda:verify(l1,bad,ins))
req,judge=n.fixture(l2)
assert judge([dict(ScanNo=40+20*i,InputA=bool(i&1),InputB=bool(i&2),OutputQ=i==3) for i in range(4)])['passed']

# A failed reopen or replay must not select a candidate revision.
from contextlib import nullcontext
from unittest.mock import patch as mock
import native_batch,os
def transaction(ops,after,replay=False,bad_token=False):
    h=dict(revision='x',files={'sample':'bytes'},rows=[dict(id=old['id'])])
    with mock.object(n.store,'editor_lock',return_value=nullcontext()),mock.object(n,'head',return_value=h), \
        mock.object(n,'directory',return_value=None),mock.object(n,'scratch',return_value=nullcontext('job')), \
        mock.object(n.store,'invoke',side_effect=[[old],[old],[old],[after]]) as call,mock.object(n,'publish') as save, \
        mock.object(native_batch,'test',return_value=dict(passed=False,stopped=True)) as run, \
        mock.dict(os.environ,{'MS4D_TRUSTED_TEST_HOST':'1'}):
        plan=t.execute('plan','x',ops,test_runtime=replay)
        assert not save.called and not run.called
        apply=lambda:t.execute('apply','x',ops,'wrong' if bad_token else plan['plan_id'],replay)
        if bad_token or after!=mid or replay:
            reject(apply)
            assert not save.called and run.called==(replay and not bad_token and after==mid)
            if bad_token:assert call.call_count==2
        else:
            assert apply()['reopened'] and save.call_count==1
transaction(add,old)
transaction(add,mid,bad_token=True)
transaction(add,mid,replay=True)
transaction(add,mid)

async def main():
    async with connect() as (s,c):
        await c('native_patch_test',expected_revision='0'*32,program_ids=[1],error='Runtime disabled')
        await c('native_patch_plan',expected_revision='0'*32,edits=[],error='1..32 edits')
        await c('native_patch_apply',expected_revision='0'*32,edits=[m.model_dump() for m in swap],plan_id='invalid',test_runtime=True,error='Runtime disabled')
asyncio.run(main())
print('PASS: native insertion, removal, rewiring, ladder order, drift, replay and MCP bounds')
