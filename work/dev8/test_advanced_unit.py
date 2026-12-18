"""Synthetic saved diagrams, no SDK or customer files."""
from pathlib import Path
import sys,asyncio,copy
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_advanced as adv
t=adv.t;n=t.n;P=t.P

def reject(fn):
    try:fn()
    except (ValueError,n.ToolError):return
    raise AssertionError('accepted unsafe edit')
def pin(i,key,access='Input',typ='BOOL'):
    return dict(id=i,name=key,key=key,type=typ,access=access)
def node(i,kind,children=None):
    return dict(id=i,kind=P+kind,children=children,ports=None,name='Part'+str(i),reference=None,template=None,
                type=kind,field=None,value=None,SiblingIndex=i,x=i*10,y=200)
def diagram(lang,pins,nodes,edges):
    return dict(id=50,language=lang,name='Example',pins=pins,nodes=nodes,targets=[],edges=edges,editable=True)
def patch(op,target,**kwargs):
    return t.Patch(program_id=50,op=op,target=target,**kwargs)
def validate(d,ops):
    t.fields(ops)
    return adv.validate(d,ops)
def block(i,typ,ports):
    b=node(i,'POUTypeUsage');b.update(type=typ,reference=100+i,template=200+i)
    b['ports']=[]
    for j,(key,access,scalar,field,value) in enumerate(ports+[('En','Input','BOOL',None,'True')]):
        b['ports'].append(dict(port=pin(i*10+j,key,access,scalar),field=field,value=value,free=bool(field) or key=='En'))
    return b
def inp(k):return (k,'Input','BOOL',None,None)
def out(k,typ='BOOL'):return (k,'Output',typ,None,None)
tm=block(10,'TON',[inp('IN'),('PT','Input','TIME','pt','T#200ms'),out('Q')])
ct=block(11,'CTU',[inp('CU'),inp('R'),('PV','Input','INT','pv','2'),out('Q'),out('CV','INT')])
tr=block(12,'R_TRIG',[inp('CLK'),out('Q')])
pins=[pin(1,'A'),pin(2,'R'),pin(3,'D','Output'),pin(4,'E','Output'),pin(5,'Done','Output'),pin(6,'CV','Output','INT')]
ports={p['id']:p for p in pins}
ports.update({p['port']['id']:p['port'] for b in (tm,ct,tr) for p in b['ports']})
edges=[dict(id=900+i,source=ports[a],target=ports[b],modifier=None) for i,(a,b) in enumerate([
    (1,100),(102,3),(1,120),(121,4),(121,110),(2,111),(113,5),(114,6)])]
d=diagram('FBD',pins,[tm,ct,tr],edges)
ops=[patch('layout',50),patch('tune',10,block='TOF',pt_ms=500),patch('tune',11,pv=3),patch('tune',12,block='F_TRIG')]
plan=validate(d,ops)
after=copy.deepcopy(d)
items=t.nodes(after)
for pos in plan[0]['positions']:items[pos['id']].update(pos)
assert items[12]['x']<items[11]['x'] and len({(x['x'],x['y']) for x in items.values()})==3
assert adv.positions(after)==plan[0]['positions']
items[10].update(type='TOF',template=222);items[12].update(type='F_TRIG',template=223)
items[10]['ports'][1]['value']='T#500ms';items[11]['ports'][2]['value']='3'
audit=adv.verify(d,after,ops,plan)
assert audit['tuned']==[10,11,12] and audit['preserved_wires']==8
for key in ('id','reference','name','x'):
    bad=copy.deepcopy(after);bad['nodes'][0][key]=9120
    reject(lambda:adv.verify(d,bad,ops,plan))
bad=copy.deepcopy(after);bad['edges'][0]['id']=0
reject(lambda:adv.verify(d,bad,ops,plan))
for op in [patch('tune',11,pt_ms=5),patch('tune',12,pv=2),patch('tune',10,block='F_TRIG'),patch('tune',11,pv=2),
           patch('layout',50,x=10000,y=100),patch('layout',50,x=500),patch('layout',11)]:
    reject(lambda:validate(d,[op]))
for key in ('CTD','CTUD'):
    other=copy.deepcopy(d);other['nodes'][1]['type']=key
    assert validate(other,[patch('tune',11,pv=40)])[0]['value']=='40'
bad=copy.deepcopy(d);bad['nodes'][0]['ports'][1]['free']=False
reject(lambda:validate(bad,[patch('tune',10,pt_ms=20)]))
bad=copy.deepcopy(d);bad['edges'][2]['source']=ports[113]
reject(lambda:adv.positions(bad))
for v in (0,-1,600001):reject(lambda:patch('tune',10,pt_ms=v))
for v in (0,-1,32768):reject(lambda:patch('tune',11,pv=v))

def contact(i,ref,inv=False,coil=False):
    x=node(i,'Coil' if coil else 'Contact')
    x.update(reference=ref,template=ref,value='Inverse' if inv else 'None')
    return x
def line(i,*children):return node(i,'PowerLine',list(children))
def lad(branch=None):
    return diagram('LAD',pins[:3],[line(10,contact(11,2,True),*([branch] if branch else []),contact(12,3,coil=True))],[])
fork=node(13,'PowerBranch',[line(14,contact(15,1)),line(16,contact(17,2))])
simple=lad();parallel=lad(fork);parallel['targets']=[15,17]
insert=patch('insert_branch',12,branches=[[dict(source=1)],[dict(source=2)]])
adv.verify(simple,parallel,[insert],validate(simple,[insert]))
third=copy.deepcopy(parallel)
t.nodes(third)[13]['children'].append(line(18,contact(19,1,True)))
third['targets'].append(19)
for left,right,op in [(parallel,third,patch('add_arm',13,branches=[[dict(source=1,mode='Inverse')]])),
                       (third,parallel,patch('remove_arm',18)),(parallel,simple,patch('remove_branch',13))]:
    adv.verify(left,right,[op],validate(left,[op]))
for op in [patch('remove_arm',14),patch('insert_branch',12,branches=[[dict(source=1)]]),
           patch('add_arm',13,branches=[[dict(source=3)]]),patch('add_arm',13,branches=[[]])]:
    reject(lambda:validate(parallel,[op]))
for case,truth in [(parallel,[False,True,False,False]),(third,[True,True,False,False])]:
    recipe,judge=n.fixture(case)
    assert judge([dict(ScanNo=40+j*20,InputA=bool(j&1),InputB=bool(j&2),OutputQ=truth[j]) for j in range(4)])['passed']
req,judge=n.fixture(after)
def row(i):
    inp=any(s<=i<s+12 for s in (30,54,78))
    falls=(42,66,90);cv=sum(s<=i for s in falls) if i<104 else 0
    return dict(ScanNo=i,t=i/10,SignalA=inp,ResetB=i>=104,PulseQ=i in falls,CountValue=cv,Reached=cv>=3,
                Delayed=any(s<=i<s+17 for s in (30,54,78)))
rows=[row(i) for i in range(20,114)]
assert judge(rows)['passed']
for scan,key in [(42,'PulseQ'),(43,'PulseQ'),(47,'CountValue'),(95,'Reached'),(47,'Delayed'),(104,'ResetB')]:
    trace=copy.deepcopy(rows)
    trace[scan-20][key]=not trace[scan-20][key]
    if key=='Delayed':
        trace[48-20][key]=True
    assert not judge(trace)['passed']
# A second layout request should be a read-only operation even when applied.
from contextlib import nullcontext
from unittest.mock import patch as mock
h=dict(revision='x',files={'example':'bytes'},rows=[dict(id=50)])
with mock.object(n.store,'editor_lock',return_value=nullcontext()),mock.object(n,'head',return_value=h), \
     mock.object(n,'directory',return_value=None),mock.object(n,'scratch',return_value=nullcontext('job')), \
     mock.object(n.store,'invoke',return_value=[after]) as call,mock.object(n,'publish') as save:
    edits=[patch('layout',50)]
    planned=t.execute('plan','x',edits)
    assert planned['unchanged']
    result=t.execute('apply','x',edits,planned['plan_id'])
    assert result['status']=='unchanged' and result['revision']=='x' and not save.called
    assert call.call_count==2 and all(c.args[2]['operations'] is None for c in call.call_args_list)

async def test():
    async with connect() as (session,call):
        await call('native_layout_plan',expected_revision='0'*32,program_id=1,x=-1,error='layout origin')
        await call('native_patch_plan',expected_revision='0'*32,edits=[dict(program_id=1,target=1,op='tune')],error='empty block')
asyncio.run(test())
print('PASS: preset guards, compatible types, layered layout, parallel LAD, replay and stale-state checks')
