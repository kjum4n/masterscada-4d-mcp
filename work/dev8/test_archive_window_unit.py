"""Check absolute window handoff from a report to its exact trend table."""
import sys,asyncio
from unittest.mock import patch
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import runtime_online as a
import native_inspect as inspect
import pen_preview as pen
import matrix
from types import SimpleNamespace as Spec

settings={1:dict(id=1,type='INT',enabled=True,template=0),2:dict(id=2,type='REAL',enabled=True,template=8)}
coverage=inspect.archive_coverage_rows([dict(signal=i) for i in [1,2,1]],settings)
assert coverage['all_inputs_planned'] and coverage['node_default_ids']==[1]
mapping=pen.trend_inputs([dict(signal=r['signal'],pen=i,archive=r['status'])
                          for i,r in enumerate(coverage['consumers'])],coverage)
assert mapping['all_inputs_planned'] and mapping['runtime_batches']==coverage['runtime_batches']
assert [r['id'] for r in mapping['runtime_batches'][0]['expected']]==[1,2]
signals=[dict(id=i,owner=3,enabled=True,archive_template=None if i==1 else 8) for i in [1,2]]
table=Spec(rows=[Spec(ids=[1,2],group='G',name='Machine')],measures=[Spec(label=v) for v in ['Pressure','Rate']])
sources=matrix.direct_sources(dict(sources=signals,matrix=dict(parameters=[1,2],columns=[4,5])),3,table)
assert sources['archiving_enabled'] and not sources['archiving_configured'] and sources['node_default_ids']==[1]
settings[1]['enabled']=None
unknown=inspect.archive_coverage_rows([dict(signal=1)],settings)
assert not unknown['runtime_batches'] and unknown['counts']=={'unknown':1}


for invalid in [-1,-2,True,False,None,1.25,'42',2**63]:
    assert not a.cache_id_available(dict(archiveItemId=invalid))
assert a.cache_id_available(dict(archiveItemId=0))
assert a.cache_id_available(dict(archiveItemId=2**63-1))
profile=dict(tags={'Pressure':[1,'INT'],'Rate':[2,'REAL']})
with patch.object(a,'profile',return_value=profile),patch.object(a,'observe',side_effect=lambda p,k,q:q({})),\
     patch.object(a,'post',return_value=dict(serverTime=9000,items=[dict(statusCode=0,archiveItemId=-1,type='INT')])) as post:
    assert a.archive_catalog(['Pressure'])['tags']['Pressure']['state']=='unavailable'
    try:a.history('Pressure')
    except a.Fault:pass
    else:raise AssertionError('negative archive ID accepted')
    assert all(row.args[0]=='GetArchiveItems' for row in post.call_args_list)
inputs=[a.ArchiveInput(id=i,type=t) for i,t in profile['tags'].values()]
meta={k:(dict(state='indexed',first_ms=1000,last_ms=9000),dict(tag=k)) for k in profile['tags']}
with patch.object(a,'profile',return_value=profile),patch.object(a,'observe',side_effect=lambda p,k,q:q({})),\
     patch.object(a,'archive_index',return_value=(9000,meta)),patch.object(a,'raw_points') as read:
    for when in [1000,0,9001,1.0,True]:
        try:a.archive_check(inputs,1,1,None,when)
        except a.ToolError:pass
        else:raise AssertionError('invalid fixed interval')
    assert not read.called
    read.return_value=([dict(source_ms=4100,value=0,quality='good')],False)
    result=a.archive_check(inputs,1,1,950,5000)
    params=result['trend_table_arguments']
    assert result['start_ms']==4000 and result['end_ms']==params['end_ms']==5000
    assert [r.args[3:] for r in read.call_args_list]==[(4000,5000,True)]*2
    assert [r['tag'] for r in params['pens']]==list(profile['tags'])
    meta['Rate'][0]['first_ms']=6000
    read.reset_mock()
    missing=a.archive_check(inputs,1,1,None,5000)
    assert read.call_count==1 and not missing['passed'] and missing['trend_table_arguments'] is None
    assert 'empty_window' in missing['checks'][1]['issues']
async def check():
    async with connect(profile='runtime') as (_,call):
        await call('runtime_archive_check',expected=[dict(id=1,type='INT')],seconds=5,end_ms=11000,
                   error='diagnostics disabled')
asyncio.run(check())
print('PASS absolute end time, future bounds, per-tag clipping, no false handoff, stdio')
