"""Bridge from offline archive bindings to a pinned Runtime selection."""
from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_inspect as i
import runtime_online as a
def use(k):return dict(signal=k)
meta={k:dict(id=k,type='REAL',enabled=True,template=10) for k in range(1,9)}
res=i.archive_coverage_rows([use(k) for k in range(1,9)]+[use(1)],meta)
assert res['all_inputs_planned'] and [len(x['expected']) for x in res['runtime_batches']]==[6,2]
assert res['runtime_batches'][1]==dict(expected=[dict(id=7,type='REAL'),dict(id=8,type='REAL')])
meta[2]['type']='STRING'
meta[3]['enabled']=False
res=i.archive_coverage_rows([use(1),use(2),use(3),use(None)],meta)
assert res['unsupported_runtime_ids']==[2] and not res['all_inputs_planned'] and res['disabled_ids']==[3]
assert res['runtime_batches']==[dict(expected=[dict(id=1,type='REAL')])]
assert not i.archive_coverage_rows([],{})['all_inputs_planned']
def pt(t,q='good',v=1):return dict(source_ms=t,quality=q,value=v)
def check(points,minimum=1,gap=None):return a.check_points(points,1000,5000,minimum,gap)
assert check([pt(2000),pt(3000),pt(4000)],3,1000)['passed']
assert check([pt(3000),pt(4000)],2,1000)['issues']==['gap_over_limit']
assert check([pt(2000)],1,1500)['largest_gap_ms']==3000
assert check([pt(2000),pt(2000)])['unique_good']==0
assert not check([pt(1000),pt(2000,'unknown'),pt(4000)])['passed']
assert not check([pt(2000,v=None)])['passed'] and check([pt(2000,v=False)])['passed']
assert not check([])['passed']
marker=check([pt(2000),dict(pt(3000,'nonzero'),quality_code=0x00A80000)])
assert marker['shutdown_markers']==1 and marker['last_shutdown_ms']==3000 and marker['unique_good']==1
assert not marker['passed'] and marker['issues']==['shutdown_marker']
real=a.ArchiveInput(id=1,type='REAL')
wrong=a.ArchiveInput(id=1,type='BOOL')
with patch.object(a,'profile',return_value=dict(tags={'A':[1,'REAL']})),patch.object(a,'observe',side_effect=AssertionError):
    for items,window,minimum,gap in [([real,wrong],60,1,None),([wrong],60,1,None),([real],301,1,None),([real],1,1,1001),([real],60,0,None)]:
        try:a.archive_check(items,window,minimum,gap)
        except a.ToolError:pass
        else:raise AssertionError('invalid request')
p=dict(tags={'A':[1,'REAL']})
def index(*_):return 5000,dict(A=(dict(state='indexed',first_ms=4000,last_ms=5000),{}))
with patch.object(a,'profile',return_value=p),patch.object(a,'observe',side_effect=lambda p,k,q:q({})),patch.object(a,'archive_index',index),patch.object(a,'raw_points',return_value=([pt(4500)],False)):
    assert a.archive_check([real],1,1,None)['trend_table_arguments']==dict(pens=[dict(tag='A',mode='exact')],seconds=1,end_ms=5000)
    assert a.archive_check([real],1,2,None)['trend_table_arguments'] is None
print('PASS table handoff only on a successful archive check')
print('PASS archive coverage bridge, batching, unknown types, quality, duplicates, edges and preflight')
