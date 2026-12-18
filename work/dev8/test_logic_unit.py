"""Synthetic ST interface, link, static analysis and atomic edit tests."""
import sys,asyncio,json,copy,os
from pathlib import Path
from contextlib import nullcontext
from unittest.mock import patch
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import logic_ops as op
m=op.m
n=op.n

def reject(fn):
    try:fn()
    except (ValueError,n.ToolError):return
    raise AssertionError('unsafe input accepted')
def pin(i,name,access='Input',providers=None):
    return dict(id=i,name=name,key=name,type='BOOL',access=access,initial='False',providers=providers or [])
def unit(i,name,body,pins,fb=False,instances=None):
    return dict(id=i,name=name,kind='FunctionBlockST' if fb else 'ProgramST',editable=True,
                pins=pins,instances=instances or [],body=body,group_id=80 if fb else 90)
def edit(mode,target,**kw):return m.Edit(op=mode,target=target,**kw)
def issues(d):return {i['code'] for i in m.diagnose(d)['diagnostics']}
def frame(s,a,b,v):
    return m.Frame(scan=s,inputs={'Alpha':a,'Beta':b},expect={'Passed':v})
fb=unit(1,'SignalPair','Result := First AND Second;',[pin(10,'First'),pin(11,'Second'),pin(12,'Result','Output')],True)
a=unit(2,'Sender','Pair(First := Alpha, Second := Beta);\nJoined := Pair.Result; Original := Alpha;',
       [pin(20,'Alpha'),pin(21,'Beta'),pin(22,'Joined','Output'),pin(23,'Original','Output')],
       instances=[dict(id=40,type='SignalPair',template=1,custom=True,name='Pair')])
b=unit(3,'Receiver','Passed := Bridge;',[pin(30,'Bridge',providers=[dict(id=23,unit=2,type='BOOL')]),pin(31,'Passed','Output')])
base=dict(libraries=[],blocks=[dict(id=1,name='SignalPair',uses=1,instances=[dict(id=40,unit=2)])],units=[fb,a,b],created=[])
assert not issues(base)
copy_op=edit('copy_block',1,name='PairOther')
wire=edit('connect',30,source=22)
changed,copies,raw,changes,report=op.apply_model(base,[copy_op,wire])
assert report['links'][0]['source']==22 and base['units'][2]['pins'][0]['providers'][0]['id']==23
after=copy.deepcopy(changed);new=copy.deepcopy(copies[0]);new['id']=4
for i,p in enumerate(new['pins']):p['id']=50+i
after['units'].append(new)
after['blocks'].append(dict(id=4,name='PairOther',uses=0,instances=[]))
assert op.verify(changed,copies,[4],after)['unchanged_port_ids']==9
bad=copy.deepcopy(after);bad['units'][0]['pins'][0]['id']=100
reject(lambda:op.verify(changed,copies,[4],bad))
switch=edit('use_block',40,source=4)
draft=edit('edit_body',4,body='Result := First OR Second;')
updated=op.apply_model(after,[draft,switch])[0]
assert updated['units'][1]['instances'][0]['template']==4
assert updated['units'][0]['body']==fb['body'] and updated['blocks'][0]['uses']==0
assert not op.apply_model(updated,[edit('disconnect',30)])[-1]['links']
for action in [edit('copy_block',1,name='signalpair'),edit('connect',30,source=23),edit('connect',30,source=31),
               edit('connect',30,source=20),edit('edit_body',1,body='First := TRUE;'),
               edit('edit_body',1,body='Result := Unknown(First);'),edit('edit_body',1,body='WHILE TRUE DO END_WHILE;'),
               edit('disconnect',20),edit('disconnect',30,body='extra'),edit('use_block',40,source=1)]:
    reject(lambda:op.apply_model(base,[action]))
reject(lambda:op.apply_model(base,[wire,wire]))
reject(lambda:op.apply_model(base,[edit('connect',20,source=31)]))
bad=copy.deepcopy(base);bad['units'].pop(1)
reject(lambda:op.apply_model(bad,[edit('edit_body',1,body='Result := Second;')]))
assert 'LINK_OUTSIDE' in issues(bad)
bad=copy.deepcopy(after);bad['units'][-1]['pins'][0]['type']='INT'
reject(lambda:op.apply_model(bad,[switch]))
bad=copy.deepcopy(base);bad['units'][1]['pins'][0]['providers']=[dict(id=31,unit=3,type='BOOL')]
assert 'PROGRAM_CYCLE' in issues(bad)
bad['units'][1]['pins'][0]['providers'][0]['type']='REAL'
assert 'LINK_TYPE' in issues(bad)
for text,code in [('First := TRUE;','ST_INPUT_WRITE'),('Result := Bad;','ST_OPERAND'),
                  ('Result := First;','UNUSED_INPUT'),('IF First THEN Result := Second; END_IF;','ST_RETAIN_PATH'),
                  ('Result := 2;','ST_TYPE')]:
    bad=copy.deepcopy(base);bad['units'][0]['body']=text
    assert code in issues(bad),(text,issues(bad))
assert m.definite('IF A THEN V := TRUE; ELSE V := FALSE; END_IF;')=={'V'}
assert not m.definite('IF A THEN IF B THEN X := TRUE; END_IF; ELSE X := FALSE; END_IF;')
assert m.location('A := TRUE;\n B := X;',', token 5 near B')==dict(line=2,column=2)
assert m.cycle({1:{2},2:{3},3:{1}})==[1,2,3,1]
assert not m.cycle({1:{2,3},2:{3}})
diagram=dict(id=101,language='FBD',nodes=[dict(id=9,ports=[dict(port=dict(id=70)),dict(port=dict(id=71))])],
             edges=[dict(id=1,source=pin(70,'A'),target=pin(71,'B')),dict(id=2,source=pin(70,'A'),target=pin(71,'B')),
                    dict(id=3,source=None,target=None)])
ld=dict(id=102,language='LAD',nodes=[dict(id=6,children=[dict(id=7,kind='.Contact',reference=None)])])
codes={r['code'] for r in m.diagnose(base,[diagram,ld])['diagnostics']}
assert {'MULTIPLE_DRIVERS','MISSING_ENDPOINT','FBD_FEEDBACK','MISSING_REFERENCE','NO_COIL'}<=codes
frames=[frame(30,False,True,True),frame(45,False,False,False)]
req,judge=op.logic_runtime.recipe(updated,frames)
assert req['steps'][-1]['unit']['feeds']==[dict(input='Bridge',program='Sender',output='Joined')]
assert judge([dict(ScanNo=f.scan+5,**f.inputs,**f.expect) for f in frames])['passed']
assert not judge([])['passed']
reject(lambda:op.logic_runtime.recipe(base,[frames[1],frames[0]]))
reject(lambda:op.logic_runtime.recipe(base,[frame(30,False,True,True),frame(31,True,False,False)]))
def trial(drift=False,stale=False):
    h=dict(revision='x',rows=[],files={'test':'bytes'})
    with patch.object(n.store,'editor_lock',return_value=nullcontext()),patch.object(n,'head',return_value=h), \
         patch.object(n,'directory',return_value=None),patch.object(n,'scratch',return_value=nullcontext('job')), \
         patch.object(n.store,'invoke',side_effect=[base,base,dict(base,created=[4]),base if drift else after]),patch.object(n,'publish') as save:
        plan=op.execute('plan','x',[1,2,3],[copy_op,wire])
        fn=lambda:op.execute('apply','x',[1,2,3],[copy_op,wire],'bad' if stale else plan['plan_id'])
        if drift or stale:
            reject(fn);assert not save.called
        else:assert fn()['reopened'] and save.call_count==1
trial();trial(True);trial(False,True)
async def main():
    async with connect() as (s,call):
        await call('native_library_browse',expected_revision='x',parent_id=-1,error='browse bounds')
        await call('native_algorithm_read',expected_revision='x',unit_ids=[1,1],error='distinct')
        await call('native_program_test',expected_revision='x',unit_ids=[1],frames=[],error='Runtime disabled')
asyncio.run(main())
print('PASS: library copy and retarget, structural validation, ST and wire diagnostics, replay and atomicity')
