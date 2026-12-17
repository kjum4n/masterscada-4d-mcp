"""Synthetic dependency tests. No lab, adapter or runtime needed."""
from pathlib import Path
from unittest.mock import patch
import sys,asyncio,json,copy
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from outputs import masterscada_mcp as m
from test_store import rejects
from validate_steps import parse,collect,exit_code


def validate(steps,items=None,connections=None):
    graph=m.graph.Graph(dict(items=items or [],connections=connections or []))
    before=copy.deepcopy((steps,graph.items,graph.edges))
    m.validation.bounded(steps)
    with patch.object(m,'invoke',side_effect=AssertionError('Adapter must not run')):
        summary,rows=m.validation.Validator(graph).run(steps,lambda r:m.clean_step(m.Step.model_validate(r)))
    assert before==(steps,graph.items,graph.edges)
    return dict(summary=summary,results=rows)


def codes(steps):return validate(steps)['summary']['by_code']


def test():
    obj=dict(op='object',name='O',parameters=[
        dict(name='A',type='BOOL',value=True),dict(name='B',type='BOOL',value=False),
        dict(name='C',type='BOOL',value=False),dict(name='D',type='REAL',value=2.3)])
    def link(a,b):return dict(op='link',source=['O',a],target=['O',b])
    assert not codes([obj,link('A','B'),link('B','C'),link('A','B')])
    assert codes([obj,link('A','B'),link('B','C'),link('C','A')])=={'CYCLE':1}
    assert codes([obj,link('A','B'),link('C','B')])=={'PROVIDER':1}
    assert codes([link('A','B'),obj])=={'ORDER':2}
    assert codes([obj,link('D','B'),link('A','a')])=={'LINK_TYPE':1,'SELF_LINK':1}
    assert codes([obj,dict(op='group',name='O')])=={'KIND':1}
    assert codes([obj,dict(op='object',name='o')])=={'CASE':1}
    assert codes([obj,dict(op='parameter',name='O',parameters=[dict(name='D',type='REAL',value=2.30000001)])])=={}
    assert codes([obj,dict(op='parameter',name='O',parameters=[dict(name='D',type='REAL',value=2.4)])])=={'CONFLICT':1}
    print('PASS: links, cycles, conflicting providers, forward references, float32 and namespace conflicts')
    screen=dict(op='screen',name='W',parent=['O'],elements=[
        dict(name='L',kind='Текст',text='N',x=2,y=2,width=90,height=20),
        dict(name='B',kind='Кнопка',text='N',fill='#888888',x=2,y=26,width=90,height=20)])
    def bind(name,prop,source):
        return dict(op='bind',parent=['O'],name='W',bindings=[dict(element=name,property=prop,source=source)])
    text=bind('L','text',['O','D'])
    visible=bind('L','visible',['O','A'])
    assert not codes([obj,screen,text,visible])
    report=validate([obj,screen,text,text])
    assert report['summary']['by_code']=={'REPEATED':1} and exit_code(report)==0
    assert codes([obj,screen,text,bind('L','text',['O','B'])])=={'ASSIGNED':1}
    assert codes([obj,screen,bind('B','text',['O','B']),bind('L','visible',['O','D'])])=={'LABEL':1,'SIGNAL_TYPE':1}
    assert codes([obj,text,screen])=={'ORDER':1}
    assert codes([obj,screen,dict(screen,height=721)])=={'CONFLICT':1}
    assert codes([obj,screen,dict(op='startup',parent=['O'],name='W'),dict(screen,name='Other'),
                  dict(op='startup',parent=['O'],name='Other')])=={'STARTUP_CONFLICT':1}
    print('PASS: property collisions, visibility types, duplicate warnings, startup conflict')
    inst=dict(op='instance',parent=['O'],name='P',template='Насос')
    def cmd(dest):return dict(op='commands',name='W',parent=['O'],commands=[dict(element='B',target=dest)])
    steps=[obj,screen,inst,cmd(['O','P','Пуск']),bind('L','mode',['O','P','Состояния','Режим'])]
    assert codes(steps)==dict(EXPANSION=1,LIBRARY_SIGNAL=2)
    assert exit_code(validate(steps))==4
    assert codes([obj,screen,inst,cmd(['O','P','РМУ'])])==dict(EXPANSION=1,LIBRARY_SIGNAL=1,BUTTON=1)
    assert codes([obj,screen,inst,cmd(['O','P','X'])])==dict(EXPANSION=1,COMMAND_PORT=1)
    assert 'MODE_PATH' in codes([obj,screen,inst,bind('L','mode',['O','P','Режим'])])
    assert 'COMMAND_OWNER' in codes([obj,screen,cmd(['X','P','Пуск'])])
    assert 'ORDER' in codes([obj,screen,cmd(['O','P','Пуск']),inst])
    print('PASS: deferred library expansion, mode, button semantics, local command owner')
    with rejects('512 KiB'):m.validation.bounded([dict(op='object',name='Я'*280000)])
    with rejects('finite'):m.validation.bounded([dict(value=float('nan'))])
    for raw in (b'[]',b'{"steps":[],"extra":true}',b'[{"op":"a","op":"b"}]',b'[1]',b' '*524289,b'[{"x":NaN}]'):
        try:parse(raw)
        except ValueError:pass
        else:raise AssertionError('Malformed input accepted')
    assert parse(json.dumps({'steps':[obj]}).encode())==[obj]
    assert parse(json.dumps([obj]).encode('utf-8-sig'))==[obj]
    print('PASS: input bounds, duplicate keys and invalid JSON values')


async def inconsistent():
    from hashlib import sha256
    signature=sha256(b'[{}]').hexdigest()
    data=dict(check='static',requires_plan=True,schema_version=1,revision='baseline',current='baseline',total=2,
              offset=0,next_offset=1,report_id='id',steps_sha256=signature,
              summary=dict(steps=1,errors=2,warnings=0,deferred=0,by_code={'SCHEMA':2}),
              results=[dict(code='SCHEMA',step=1,severity='error')])
    async def call(tool,**args):
        if args['offset']==0:return data
        assert args['report_id']=='id' and args['expected_revision']==args['revision']=='baseline'
        return dict(data,offset=1,next_offset=None,**bad)
    for bad in (dict(report_id='other'),dict(revision='bad'),dict(results=[]),dict(steps_sha256='bad')):
        try:await collect(call,[{}],limit=1)
        except ValueError:continue
        raise AssertionError('Page mismatch accepted')
    print('PASS: pinned steps, reply headers, revision and page length')


if __name__=='__main__':
    test()
    asyncio.run(inconsistent())
