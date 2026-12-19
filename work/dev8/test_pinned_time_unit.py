"""Check deterministic bounds on journal, event context and table requests."""
from pathlib import Path
from unittest.mock import patch
import sys,asyncio
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
end=1700000000000
start=end-4000
now=end+10000
profile=dict(tags={'Value':[1,'REAL']})
times=[start,start+10,start+2000,end-10,end]
def post(method,**kw):
    if method=='GetArchiveItems':
        return dict(serverTime=now,items=[dict(statusCode=0,type='REAL',archiveItemId=1,startTime=start-10,endTime=now)])
    if method=='GetArchivedEvents':
        assert kw['startTime']==start and kw['endTime']==end+1 and not kw['filter']
        return dict(recs=[[True,'Start',2,t,t,False,1] for t in times])
    assert method=='HistoryReadRaw'
    assert kw['parameters']['startTime']==start and kw['parameters']['endTime']==end+1
    return dict(data=[dict(archiveItemId=1,values=[[t,i,0] for i,t in enumerate(times)])])
def reject(fn):
    try:fn()
    except a.ToolError:return
    raise AssertionError('invalid window accepted')
def observe(p,k,q):return dict(connection='connected',**q({}))
def table(stamp,cursor=None):
    return a.trend_table([a.TablePen(tag='Value')],4,0,10,3,cursor,end_ms=stamp)
def journal(stamp,cursor=None):
    return a.alarm_journal(seconds=4,limit=3,cursor=cursor,end_ms=stamp)

with patch.object(a,'post',side_effect=post),patch.object(a,'profile',return_value=profile),\
     patch.object(a,'observe',side_effect=observe),patch.object(a,'state',return_value='test'):
    result=a.event_context(['Value'],4,2000,0,8,end)
    assert result['start_ms']==start and result['end_ms']==end
    events=result['records']
    assert [e['window_clipped'] for e in events]==[True,True,False,True,True]
    assert ['review_window' in e for e in events]==[False,False,True,False,False]
    assert events[2]['review_window']==dict(seconds=4,end_ms=end)
    short=a.event_context(['Value'],4,10,0,8,end)['records']
    for event in short[1:-1]:
        span=event['review_window']
        assert span['seconds']==1
        assert start<=span['end_ms']-1000<=event['event_ms']-10
        assert event['event_ms']+10<=span['end_ms']<=end
    for call in (table,journal):
        page=call(end)
        cursor=page['next_cursor']
        assert cursor
        reject(lambda:call(end-1,cursor))
        reject(lambda:call(None,cursor))
        last=call(end,cursor)
        rows=page['rows']+last['rows']
        if call is table:assert [r['time_ms'] for r in rows]==times
        else:assert [r['event_ms'] for r in rows]==times[::-1]
        assert last['next_cursor'] is None
        reject(lambda:call(4000))
    reject(lambda:table(now+1))
    reject(lambda:journal(10**15))
    reject(lambda:a.event_context(['Value'],4,1000,0,1,now+1))
# The transport excludes endTime. Force several splits and a single-millisecond request.
def dense(method,**kw):
    lo,stop=kw['parameters']['startTime'],kw['parameters']['endTime']
    assert method=='HistoryReadRaw' and start<=lo<stop<=start+8
    rows=[[ms,1,0] for ms in range(lo,stop)]
    return dict(data=[dict(archiveItemId=1,values=rows[:2],areMoreValues=len(rows)>2)])
with patch.object(a,'post',side_effect=dense):
    for hi in [start,start+1,start+6,start+7]:
        points,more=a.raw_points({},dict(archiveItemId=1),'REAL',start,hi,True)
        assert not more and [v['source_ms'] for v in points]==list(range(start,hi+1))
async def check():
    async with connect(profile='runtime') as (session,call):
        tools={t.name:t for t in (await session.list_tools()).tools}
        for name in ['runtime_trend_table','runtime_alarm_journal','runtime_event_context']:
            schema=tools[name].input_schema
            assert 'end_ms' in schema['properties'] and 'end_ms' not in schema.get('required',[])
            assert tools[name].annotations.read_only_hint
if __name__=='__main__':
    asyncio.run(check())
    print('PASS pinned time, edge clipping, subsecond radius, future rejection and cursor binding')
