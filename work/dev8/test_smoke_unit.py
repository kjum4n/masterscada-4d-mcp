"""In-memory smoke test contract: no lab access, no runtime or server launch."""
from types import SimpleNamespace as Obj
from copy import deepcopy
import asyncio
from smoke import Smoke,Failure,READ,OTHER,ALLOWED,verify_tools,inventory,verify_screen


def fails(action):
    try:action()
    except Failure:return
    raise AssertionError('Expected invalid report to be rejected')


def tools():
    return [Obj(name=name,annotations=Obj(read_only_hint=name in READ,destructive_hint=False,open_world_hint=False),
                input_schema=dict(properties=dict(dry_run=dict(default=True)))) for name in sorted(READ|OTHER)]


def test():
    valid=tools()
    verify_tools(valid)
    fails(lambda:verify_tools(valid[:-1]))
    fails(lambda:verify_tools(valid+[valid[0]]))
    for name in ('demo_revision','demo_rollback','demo_apply'):
        items=tools()
        tool=next(i for i in items if i.name==name)
        tool.annotations.read_only_hint=name not in READ
        fails(lambda:verify_tools(items))
    items=tools()
    next(i for i in items if i.name=='demo_rollback').input_schema['properties']['dry_run']['default']=False
    fails(lambda:verify_tools(items))
    print('PASS: missing, duplicate and unsafe tool metadata, rollback default')
    screen=dict(id=1,kind='screen',path=['A'],width=100,height=100)
    button=dict(id=2,kind='element',parent_id=1,path=['A','B'],z=1,x=10,y=2,width=23,height=35)
    param=dict(id=3,kind='parameter',path=['P'])
    e=dict(id=4,kind='command',source=dict(id=2,path=button['path'],property='Designer.Layout.IsChecked',pin_id=5),
           target=dict(id=3,path=param['path']))
    meta=dict(total_items=3,total_connections=1,counts=dict(screen=1,element=1,parameter=1),links=dict(command=1))
    rows=[screen,button,param]
    assert len(inventory(meta,rows,[e]))==3
    wrong=dict(e,source=e['target'],target=e['source'])
    fails(lambda:inventory(meta,rows,[wrong]))
    fails(lambda:inventory(meta,rows,[dict(e,target=dict(e['target'],path=['bad']))]))
    fails(lambda:inventory(meta,rows+[button],[e]))
    details=dict(connected_only=False,screen=screen,summary=dict(elements=1,connected=1,bindings=0,commands=1))
    result=dict(number=1,element=button,bindings=[],commands=[e])
    def verify(row):return verify_screen(screen,[button],details,[row])
    assert len(verify(result))==1
    fails(lambda:verify(dict(result,element=dict(button,x=200))))
    fails(lambda:verify(dict(result,commands=[wrong])))
    fails(lambda:verify(dict(result,number=2)))
    fails(lambda:verify(dict(result,commands=[])))
    print('PASS: geometry, direction, element order, item counts and missing command')
    for strict,level,code in [(False,'warning',0),(True,'warning',2),(False,'failed',2),
                              (False,'error',3),(True,'skipped',0)]:
        suite=Smoke(strict=strict)
        suite.add('X','test',level)
        assert suite.result()['exit_code']==code
    print('PASS: error, discrepancy, optional and strict warning exit codes')


async def checks():
    calls=[]
    async def disallow(tool,**kw):calls.append(tool)
    check=Smoke()
    check.request=disallow
    for tool in (READ|OTHER)-ALLOWED:
        try:await check.call(tool)
        except Failure:continue
        raise AssertionError(tool)
    assert not calls
    print('PASS: blocked every operation outside smoke allowlist, including C# previews')
    check.head='baseline'
    check.header=dict(revision='baseline',sha256='a'*64,version='1',project='demo')
    check.pin=dict(revision='baseline',expected_revision='baseline')
    page=dict(check.header,current='baseline',offset=0,next_offset=1,total=2,results=[1],report_id='t')
    async def fake(tool,**kw):
        assert tool=='demo_screen'
        if kw['offset']==0:return deepcopy(page)
        assert kw['report_id']=='t' and kw['expected_revision']=='baseline'
        result=dict(page,offset=1,next_offset=None,results=[2])
        result.update(change)
        return result
    check.request=fake
    change={}
    assert (await check.pages('demo_screen'))[1]==[1,2]
    for change in (dict(report_id='other'),dict(revision='bad'),dict(current='new'),dict(results=[]),
                   dict(sha256='b'*64),dict(total=3),dict(offset=2),dict(next_offset=2)):
        try:await check.pages('demo_screen')
        except Failure:continue
        raise AssertionError(change)
    print('PASS: stale head, cursor, checksum, short page and query token')
    baseline=dict(revision='baseline',sha256='b'*64,action='baseline')
    tip=dict(revision='x',sha256='c'*64,parent='baseline',parent_sha256=baseline['sha256'],action='apply')
    async def history(tool,**kw):
        return dict(current='x',items=[tip,baseline],total=2,has_more=False,next_offset=None)
    check.request=history
    assert len(await check.history('x',2))==2
    tip['parent_sha256']='0'*64
    try:await check.history('x',2)
    except Failure:pass
    else:raise AssertionError('Broken history')
    print('PASS: inconsistent history hash rejected')


if __name__=='__main__':
    test()
    asyncio.run(checks())
