"""No editor or Runtime required. Test existing FB edits and enum guards."""
import asyncio,sys,copy
from pathlib import Path
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import logic_ops as op,logic_enum as enum,logic_bits as bits,logic_timer as timer
m=op.m
def reject(fn):
    try:fn()
    except (ValueError,m.n.ToolError):return
    raise AssertionError('expected rejection')
def fb(k,name='Pair'):
    return dict(id=k,name=name,kind='FunctionBlockST',editable=True,body='Done := Enable;',
                pins=[dict(id=k*10+i,type='BOOL',access=a,initial='False',name=n,providers=[])
                      for i,(n,a) in enumerate([('Enable','Input'),('Done','Output')])],instances=[],locals=[],comments=None)
def data(*items):
    return dict(units=list(items),blocks=[dict(id=u['id'],name=u['name'],instances=[],uses=0) for u in items])
a,b=fb(1),fb(2,'Leaf')
nest=m.Edit(op='nest_block',target=1,source=2,name='Child',body='Child(Enable := Enable); Done := Child.Done;')
next_model,_,_,_,_=op.apply_model(data(a,b),[nest])
after=copy.deepcopy(next_model)
after['blocks'][1]['instances'][0]['id']=after['units'][0]['instances'][0]['id']=101
assert op.verify(next_model,[],[],after)['nested_ids']==[101]
assert m.program(after['units'][0],m.index(after)[0]).definitions[0].name=='Leaf'
reject(lambda:op.apply_model(after,[m.Edit(op='nest_block',target=2,source=1,name='Inner',body='Inner(Enable := Enable); Done := Inner.Done;')]))
reject(lambda:op.apply_model(after,[m.Edit(op='use_block',target=101,source=1)]))
bad=copy.deepcopy(after)
bad['units'][0]['instances'][0]['template']=1
assert 'FB_RECURSION' in {v['code'] for v in m.diagnose(bad)['diagnostics']}
reject(lambda:op.verify(next_model,[],[],bad))
d=fb(3,'Signals')
d['pins'][0].update(type='DWORD',initial='0')
d['body']='     Done := Enable.31;'
d['comments']='opaque'
idx=m.existing.editable_tokens(d)[0]['token']
def patch(x='0',t=idx,expected='31'):
    return op.apply_model(data(d),[m.Edit(op='edit_token',target=3,token=t,expected=expected,body=x)])[0]['units'][0]
assert patch()['body']=='     Done := Enable.0;' and patch()['comments']==d['comments']
for x in ('32','-1','01','31','1; Done := TRUE;','FALSE'):reject(lambda:patch(x))
reject(lambda:patch('1',idx,'0'))
reject(lambda:op.apply_model(data(d),[m.Edit(op='edit_body',target=3,body='Done := TRUE;')]))
req,judge=bits.recipe(d,[0,2**31])
assert judge([dict(ScanNo=30,Result0=False),dict(ScanNo=42,Result0=True)])['passed']
assert not judge([])['passed'] and 'Enable' not in str(req)
for values in ([],[-1],[2**32],[True],[0]*21):reject(lambda:bits.recipe(d,values))
d['pins'][0]['type']='SYSTEM_DWORD_PARAM'
d['body']='Done := Enable.Value.3;'
assert m.diagnose(data(d))['profiles'][0]['fields'][0]['type']=='DWORD'
d['body']='Done := Enable.Invalid.3;'
assert m.diagnose(data(d))['diagnostics'][0]['code']=='FIELD_NAME'
d=fb(3,'TimerBox')
d['instances']=[dict(id=56,name='Delay',custom=False,type='TOF',template=54)]
d['body']='Delay(IN := Enable, PT := T#1s); Done := Delay.Q;'
assert timer.timer(d,56)==('TOF',1000)
assert timer.timer(patch('T#1500ms',m.existing.editable_tokens(d)[0]['token'],'T#1s'),56)==('TOF',1500)
reject(lambda:timer.timer(d,55))
for kind,on,off in [('TON',40,70),('TOF',30,80),('TP',30,40)]:
    _,judge=timer.recipe(kind,1000)
    rows=[dict(ScanNo=i,t=i*.1,PulseIn=30<=i<70,TimerOut=on<=i<off) for i in range(20,111)]
    assert judge(rows)['passed'] and not judge([])['passed']
    assert not judge([dict(row,t=row['t']*2) for row in rows])['passed']
e=[dict(id=42,name='Mode',values=[dict(code='0'),dict(code='7')])]
assert enum.prepare(e,42,'ModeV2',['Auto','Manual'])[1]['code']=='7'
for labels in (['Auto'],['A','a'],['A',' B'],['x',';']):reject(lambda:enum.prepare(e,42,'Modes',labels))
reject(lambda:enum.prepare(e,42,'mode',['Auto','Manual']))
labeled=[dict(id=42,name='Test Mode',values=[dict(name='Primary',code='0'),dict(name='Other',code='7')])]
assert enum.prepare(labeled,42,'Test Mode',['Primary','Backup'],True)[1]['code']=='7'
for labels in (['Other','Primary'],['Primary','Other'],['Other','New']):
    reject(lambda:enum.prepare(labeled,42,'Test Mode',labels,True))
reject(lambda:enum.prepare(labeled,42,'Test Mode',['Primary','Backup']))
async def main():
    async with connect() as (session,c):
        names={x.name for x in (await session.list_tools()).tools}
        assert {'native_enum_plan','native_enum_apply','native_bit_test','native_timer_test'}<=names
        await c('native_bit_test',expected_revision='x',block_id=1,words=[2],error='Runtime disabled')
        await c('native_timer_test',expected_revision='x',block_id=1,declaration_id=8,error='Runtime disabled')
asyncio.run(main())
print('PASS: nested FB, token spans, DWORD, field names, enum codes and timer edges')
