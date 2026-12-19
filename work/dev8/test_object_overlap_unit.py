"""Compare interval merges and intersections to a small millisecond timeline."""
import sys,random,asyncio
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import runtime_online as a

def compare(times):
    res=a.object_overlap(times)
    sets={path:{t for x,y in spans for t in range(x,y)} for path,spans in times.items()}
    levels=[sum(t in points for points in sets.values()) for t in range(48)]
    assert res['peak_objects']==max(levels)
    assert res['any_active_ms']==sum(n>0 for n in levels)
    assert res['multiple_objects_ms']==sum(n>1 for n in levels)
    assert res['single_object_ms']==sum(n==1 for n in levels)
    assert {r['object_path']:r['active_ms'] for r in res['objects']}=={k:len(s) for k,s in sets.items()}
    expected={(k,j):len(s & t) for k,s in sets.items() for j,t in sets.items() if k<j and s & t}
    assert {(r['first'],r['second']):r['overlap_ms'] for r in res['pairs']}==expected
    return res

compare({})
compare(dict(A=[(0,2),(2,2)],B=[(2,4)]))
shared=compare(dict(A=[(1,9),(1,3),(6,11)],B=[(3,4),(4,8),(9,12)],C=[(5,6)]))
assert shared['pairs'][0]==dict(first='A',second='B',overlap_ms=7,intervals=2,longest_ms=5)
rng=random.Random(7)
for _ in range(150):
    compare({str(j):[sorted(rng.choices(range(48),k=2)) for i in range(rng.randrange(9))] for j in range(6)})
many=a.object_overlap({str(i):[(1,3)] for i in range(30)})
assert many['objects_truncated'] and many['pairs_truncated'] and many['peak_objects']==30
assert many['pair_count']==435 and len(many['objects'])==len(many['pairs'])==25
rows=[]
for n in range(60):
    for when,op in [(100,'activated'),(200,'cleared')]:
        rows.append(dict(object_path='A' if n else 'B',archive_alarm=n+1,message='Fault',severity=1,event=op,
            timestamp=a.instant(when),event_ms=when,active_since=a.instant(100),duration_ms=100))
out=a.alarm_cycles(rows,dict(possibly_more=True),2,True)
assert out['cycles_truncated'] and out['partial'] and out['object_overlap']['peak_objects']==2
assert out['object_overlap']['objects'][0]['paired_cycles']==59 and out['paired_only']['peak_concurrent']==60
assert 'object_overlap' not in a.alarm_cycles(rows,dict(possibly_more=False),2)
async def run():
    async with connect(profile='runtime') as (_,call):
        await call('runtime_alarm_cycles',by_object=True,pages=9,error='page budget')
asyncio.run(run())
print('PASS 150 timeline comparisons, adjacent boundaries, 60 simultaneous cycles, top lists, stdio')
