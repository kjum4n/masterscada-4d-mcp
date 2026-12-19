"""PublishData has conditional statusCode, separate from archive status."""
import sys,asyncio
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import runtime_online as a

def obs(**kw):return a.published_point(kw,'BOOL',1000,100)
pts=[obs(value=False,sourceTime=1000),obs(value=True,statusCode=0,sourceTime=400),
     obs(value=None,statusCode=9,sourceTime=1010),obs(value=True,statusCode=None),obs(),obs(value=None)]
assert pts[0]['quality']=='unknown' and pts[0]['effective_quality_code']==0
assert pts[1]['quality_code']==0 and pts[1]['status_encoding']=='explicit'
assert a.point(dict(value=0),'INT',1000,100)['quality']=='unknown'
assert a.published_point(dict(value=0),'INT',1000,100)['effective_quality']=='good'
def review(rows,total):
    return a.quality_summary(dict(type='BOOL',monitored_item_status=0,state='observed',samples=rows),total)
s=review(pts,7)
assert s['raw']==dict(good=1,unknown=4,nonzero=1)
assert s['effective']==dict(good=2,unknown=3,nonzero=1)
assert s['encoding']==dict(explicit=2,implicit_zero=1,unknown=3)
assert s['timestamp_age']==dict(fresh=1,stale=1,clock_skew=1,unknown=3)
assert s['truncated'] and s['missing_values']==3 and s['nonzero_codes']==[9] and s['transitions']==2
assert review([],0)['last'] is None
async def run():
    async with connect(profile='runtime') as (_,call):
        for args in [dict(tags=[]),dict(tags=['A'],seconds=6),dict(tags=list('abcdefghi'))]:
            await call('runtime_quality_review',**args,error='select 1..8')
asyncio.run(run())
print('PASS PublishData inference, raw status, nulls, transitions, age, counts, truncation and stdio')
