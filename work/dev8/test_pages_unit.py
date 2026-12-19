"""Synthetic test of pagination and snapshot boundaries, no external services."""
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a

def refusal(fn,error):
    try:fn()
    except (a.Fault,a.ToolError) as e:assert error in str(e),e
    else:raise AssertionError('accepted invalid input')

def fetch(lo,hi):
    return [[t,1,0] for t in range(lo,min(lo+3,hi+1))],hi-lo>=3
rows=a.complete_window(fetch,100,115)
assert [r[0] for r in rows]==list(range(100,116))
refusal(lambda:a.complete_window(lambda lo,hi:([],True),1,1),'archive_too_dense')
refusal(lambda:a.complete_window(lambda lo,hi:([[hi+1,0,0]],False),1,8),'invalid_response')
p=dict(tags={'A':[1,'REAL'],'B':[2,'REAL']})
def read(*args,**kwargs):
    return dict(connection='connected',session=1,samples=[{'source_ms':t} for t in (4,4,5,8,9)])
with patch.object(a,'profile',return_value=p),patch.object(a,'history',side_effect=read) as h,patch.object(a,'state',return_value=1) as state:
    page=a.history_page('A',limit=2)
    assert 'session' not in page and len(page['samples'])==2 and page['total']==5
    tok=page['next_cursor']
    refusal(lambda:a.history_page('B',limit=2,cursor=tok),'settings changed')
    refusal(lambda:a.history_page('A',limit=3,cursor=tok),'settings changed')
    mid=a.history_page('A',limit=2,cursor=tok)
    refusal(lambda:a.history_page('A',limit=2,cursor=tok),'expired cursor')
    last=a.history_page('A',limit=2,cursor=mid['next_cursor'])
    assert h.call_count==1 and last['next_cursor'] is None and last['offset']==4
    assert [row['source_ms'] for r in (page,mid,last) for row in r['samples']]==[4,4,5,8,9]
    tok=a.history_page('A',limit=2)['next_cursor']
    state.return_value=2
    assert a.history_page('A',limit=2,cursor=tok)==dict(connection='runtime_restarted')
    with patch.object(a,'monotonic',return_value=1):
        tok=a.history_page('A',limit=2)['next_cursor']
    with patch.object(a,'monotonic',return_value=122):
        refusal(lambda:a.history_page('A',limit=2,cursor=tok),'expired cursor')
print('PASS archive window limits, same-time records, single-use cursor, expiry, scope and restart')

def rec(t,v,quality=0):
    return a.point(dict(sourceTime=t,value=v,statusCode=quality),'BOOL' if type(v)==bool else 'REAL',10000,100)
points=[rec(100,5),rec(100,6),rec(200,700,22),rec(300,14,None),rec(9000,3),rec(9800,None)]
v=a.summarize(points,'REAL',1000,6)
assert v['records']==6 and v['gap_count']==1 and v['largest_interval_ms']==8700
assert v['stats']['maximum']==6 and v['stats']['minimum']==3 and v['duplicate_timestamps']==1
assert v['quality']==dict(good=4,nonzero=1,unknown=1,nulls=1)
assert sum(b['good_points'] for b in v['buckets'])==3 and any(b['records']==0 for b in v['buckets'])
v=a.summarize([rec(1,True),rec(2,False),rec(8,True),rec(9,False,77)],'BOOL',3,5)
assert v['stats']==dict(good_points=3,changes_between_adjacent_good_samples=1,first=True,last=True,true_samples=2,false_samples=1)
assert a.summarize([],'INT',0,1)['buckets']==[]
assert a.summarize([rec(1,1),rec(1,2)],'INT',0,50)['buckets'][0]['maximum']==2
print('PASS trend gaps, discrete changes, unknown and bad quality, extrema, ties and nulls')
