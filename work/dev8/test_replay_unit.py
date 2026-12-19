from client import connect
import asyncio
def point(t,c):
    return dict(observed_ms=t,connected=True,value=10,counter=c,counter_ms=t if c is not None else None)
async def test():
    async with connect() as (_,call):
        values=[point(1000,1),point(1100,2),point(1700,2),dict(observed_ms=1800,connected=False),
                point(1900,2),point(2000,3),point(2020,None)]
        result=await call('runtime_observation_review',rows=values,stale_ms=500)
        assert [w['state'] for w in result['windows']]==['unknown','fresh','stale','disconnected','unknown','fresh','unknown']
        assert result['disconnects']==result['recoveries']==1 and result['value_changes']==0
        await call('runtime_observation_review',rows=values[::-1],error='must increase')
        await call('runtime_observation_review',rows=[dict(observed_ms=2,connected=False,value=1)],error='must not carry')
        values=[dict(observed_ms=t,connected=True,counter=t,value=True) for t in range(100,130)]
        result=await call('runtime_observation_review',rows=values)
        assert result['windows'][0]['state']=='unknown' and len(result['windows'])==1
        assert result['counter_increases']==29 and result['quality']=={'unknown':30}
        print('PASS replay without network, fresh, stale, disconnected, recovered, missing metadata')
asyncio.run(test())
