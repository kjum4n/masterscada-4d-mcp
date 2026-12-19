"""Archived object identity checks for repeated labels over the same event window."""
from pathlib import Path
from unittest.mock import patch
import asyncio,sys,os
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a

stamp=1700000000000
left,right='Test.Stand.A','Test.Stand.B'
def rule(path,priority=6):
    return a.AlarmExpectation(object_path=path,message='Pressure',severity=priority)
def sample(path,priority=6):
    return [True,'Pressure',priority,stamp,stamp,False,1,path,1]
def post(method,**kw):
    if method=='GetArchivedEvents':
        assert kw['endTime']==stamp+1001 and kw['fields'][-2]['name']=='EventFullObjectName'
        return dict(recs=events)
    assert method=='GetArchiveItems'
    return dict(items=[],serverTime=stamp+5000)
def run(*expected):
    return a.alarm_check(expected,10,100,1,stamp+1000)
def observe(p,k,fn):return dict(connection='connected',**fn({}))
with patch.object(a,'post',side_effect=post),patch.object(a,'observe',side_effect=observe),\
     patch.object(a,'profile',return_value={'tags':{'Raw':[1,'REAL']}}):
    events=[sample(left),sample(right,7)]
    assert run(rule(left),rule(right,7))['passed']
    wrong=run(rule(left),rule(right))
    assert not wrong['passed'] and [r['result'] for r in wrong['checks']]==['matched','wrong_priority']
    assert run(rule(left.lower()))['checks'][0]['result']=='other_object_only'
    assert run(rule(left),rule('Missing'))['checks'][1]['result']=='other_object_only'
    view=a.event_context(['Raw'],10,500,0,1,stamp+1000,right)
    assert view['examined']==2 and view['matched']==1 and view['records'][0]['object_path']==right
    assert not a.event_context(['Raw'],10,500,0,1,stamp+1000,'Other')['records']
    events.append(sample(None))
    uncertain=run(rule(left))
    assert not uncertain['passed'] and uncertain['checks'][0]['result']=='unresolved_object'
    events[-1][1]='different'
    assert run(rule(left))['passed']
    for choices in [[rule(left),rule(None)],[rule(left),rule(left)],[rule(' leading')]]:
        try:run(*choices)
        except a.ToolError:pass
        else:raise AssertionError('invalid object filter')
async def main():
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    async with connect(profile='runtime') as (_,call):
        await call('runtime_alarm_check',expected=[rule(left).model_dump(),rule(None).model_dump()],error='every expectation')
        await call('runtime_event_context',tags=['A'],object_path=' ',error='invalid archive object path')
if __name__=='__main__':
    asyncio.run(main())
    print('PASS owner-specific checks, priorities, missing, unresolved, exact context filters and stdio')
