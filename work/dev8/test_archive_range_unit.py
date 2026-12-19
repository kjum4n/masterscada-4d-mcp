"""Read independent slices in one Runtime session with exact boundary ownership."""
from client import entry,connect
from unittest.mock import patch
import sys,asyncio
from contextlib import nullcontext
sys.path.insert(0,str(entry.parent))
import runtime_online as a
profile=dict(project_id='test',version='1',tags={'Test':[1,'INT']})
start=100000
month=31*86400000
now=start+month
end=start+4000
def reject(fn):
    try:fn()
    except a.ToolError:return
    raise AssertionError('invalid range request')
def page(cursor=None,**args):
    return a.archive_range(**dict(dict(tag='Test',start_ms=start,stop_ms=end,slice_ms=1000,limit=2,cursor=cursor),**args))
def point(t,v):return dict(source_ms=start+t,value=v,quality='good')
data=[point(t,i) for i,t in enumerate([0,999,999,1000,3000,3999,4000])]
def raw(args,meta,typ,lo,hi,paged):
    assert hi-lo<300000 and paged
    return [r for r in data if lo<=r['source_ms']<=hi],False
meta=dict(state='indexed',type='INT',first_ms=start,last_ms=now)
with patch.object(a,'profile',return_value=profile),patch.object(a,'access',side_effect=lambda p:nullcontext({})),\
     patch.object(a,'state',return_value=1) as state,patch.object(a,'archive_index',return_value=(now,{'Test':(meta,{})})),\
     patch.object(a,'raw_points',side_effect=raw) as reads:
    for bad in [dict(tag='X'),dict(stop_ms=start),dict(start_ms=0),dict(stop_ms=now+1),dict(slice_ms=999),
                dict(start_ms=start+1,stop_ms=now+1),dict(limit=501)]:
        reject(lambda:page(**bad))
    reads.assert_not_called()
    first=page()
    token=first['next_cursor']
    reject(lambda:page(token,limit=4))
    out=first['samples'][:]
    rows=[len(out)]
    while first['next_cursor']:
        first=page(first['next_cursor'])
        rows.append(len(first['samples']))
        out.extend(first['samples'])
        assert first['records_read']==len(out)
    assert first['complete'] and reads.call_count==4 and rows==[2,1,1,0,2] and out==data[:-1]
    reject(lambda:page(token))
    live=page()['next_cursor']
    state.return_value=2
    assert page(live)==dict(connection='runtime_restarted')
    live=page()['next_cursor']
    with patch.object(a,'monotonic',return_value=10**15):reject(lambda:page(live))
    meta.update(state='unavailable')
    unavailable=page()
    assert not unavailable['complete'] and unavailable['resume_ms']==start and not unavailable['next_cursor']
    meta.update(state='indexed',first_ms=now-1,last_ms=now-1)
    data=[point(month-1,1)]
    reads.reset_mock()
    count=0
    cursor=None
    while True:
        chunk=page(cursor,stop_ms=now,slice_ms=300000)
        count+=1
        cursor=chunk['next_cursor']
        if not cursor:break
        assert count<=8928
    assert chunk['complete'] and count==8928 and chunk['samples']==data and reads.call_count==1
async def test():
    import os
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    async with connect(profile='runtime') as (_,call):
        await call('runtime_archive_range',tag='Test',start_ms=start,stop_ms=end,error='diagnostics disabled')
asyncio.run(test())
print('PASS month, empty windows, duplicate stamps, restart, cursor expiry, unavailable archive and stdio')
