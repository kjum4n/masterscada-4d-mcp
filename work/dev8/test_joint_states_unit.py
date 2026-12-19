"""Independent millisecond-grid oracle for simultaneous archive coverage."""
from client import entry,connect
from collections import Counter
from random import Random
from unittest.mock import patch
import sys,asyncio
sys.path.insert(0,str(entry.parent))
import runtime_online as a
def pt(t,v,q='good'):return dict(source_ms=t,value=v,quality=q)
s={'A':[pt(0,False),pt(10,True),pt(20,True),pt(30,False)],
   'B':[pt(0,True),pt(5,False),pt(15,True),pt(25,False),pt(30,True)]}
out=a.joint_states(s,0,30,10)
assert out['complete'] and out['by_active_count_ms']==[5,15,10]
assert next(r for r in out['states'] if r['active']==['A'])==dict(active=['A'],duration_ms=10,segments=2,longest_ms=5)
assert next(r for r in out['states'] if r['active']==['A','B'])['longest_ms']==10
s['B'].append(pt(30,True))
assert a.joint_states(s,0,30,10)['unknown_ms']==5
s['B']=[]
absent=a.joint_states(s,0,30,10)
assert absent['unknown_ms']==30 and absent['all_off_ms'] is None and absent['states']==[]
rng=Random(157)
for _ in range(300):
    gap=rng.randrange(1,10)
    series={str(k):[pt(t,rng.choice([True,False,False,True,None]),rng.choice(['good']*5+['bad']))
                    for t in sorted(rng.choices(range(21),k=rng.randrange(5,22)))] for k in range(rng.randrange(2,7))}
    result=a.joint_states(series,0,20,gap)
    def state(rows,t):
        unique=Counter(r['source_ms'] for r in rows)
        left=[r for r in rows if r['source_ms']<=t]
        right=[r for r in rows if r['source_ms']>t]
        if left and right:
            first,last=left[-1],right[0]
            if last['source_ms']-first['source_ms']>gap:return None
            if all(unique[r['source_ms']]==1 and r['quality']=='good' and r['value'] is not None for r in [first,last]):
                return first['value']
    values=[{k:state(series[k],t) for k in series} for t in range(20)]
    known=[r for r in values if None not in r.values()]
    assert len(known)==result['covered_ms'] and result['unknown_ms']==20-len(known)
    assert result['missing_ms']=={k:sum(r[k] is None for r in values) for k in series}
    assert Counter(tuple(k for k,v in r.items() if v) for r in known)=={tuple(r['active']):r['duration_ms'] for r in result['states']}
with patch.object(a,'profile',return_value=dict(tags={'A':[1,'BOOL'],'B':[2,'INT']})),patch.object(a,'observe',side_effect=AssertionError):
    for names in [['A','B'],['A','C'],['A','A']]:
        try:a.state_summary(names,20,5000,None)
        except a.ToolError:pass
        else:raise AssertionError('unapproved pair')
async def test():
    async with connect(profile='runtime') as (_,call):
        await call('runtime_state_summary',tags=['A','A'],error='distinct BOOL')
        await call('runtime_state_summary',tags=['A','B'],max_gap_ms=0,error='invalid interval')
asyncio.run(test())
print('PASS 300 random archive grids, duplicates, gaps, partial intervals and stdio')
