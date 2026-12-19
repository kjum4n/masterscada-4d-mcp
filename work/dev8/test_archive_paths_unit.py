"""Compare recorded data at both endpoints. Never let a good provider mask a failed input."""
import sys,asyncio,os
from client import connect,entry
from unittest.mock import patch
sys.path.insert(0,str(entry.parent))
import native_inspect as i
import runtime_online as a

uses=[dict(signal=j) for j in range(1,12)]+[dict(signal=1),dict(signal=None)]
settings={j:dict(id=j,type='REAL') for j in range(1,13)}
settings[8]['type']='BOOL'
settings[9]['type']=settings[10]['type']='STRING'
sources={1:[12],2:[12],3:[12],4:[12],5:[5],6:[1,2],7:[8],9:[10],11:[99]}
view=i.archive_paths(uses,settings,sources)
assert len(view['paths'])==11 and len(view['providers'])==1
assert [len(g['paths']) for g in view['path_batches']]==[3,1]
assert [r['reason'] for r in view['paths'][4:]]==['self_link','multiple_providers','type_mismatch','no_direct_provider',
                                                   'unsupported_type','no_direct_provider','unsupported_provider']
assert [(r['batch_index'],r['path_index']) for r in view['paths'][:4]]==[(0,0),(0,1),(0,2),(1,0)]
def link(k,p=12,typ='REAL'):return a.ArchivePath(signal=k,provider=p,type=typ)
bundle=[link(1),link(2),link(3,4)]
def verify(items):return a.verify_paths(items,10,1,None,30000)
with patch.object(a,'profile',side_effect=AssertionError):
    for bad in [[],[link(1,1)],bundle+ [link(4)],[link(1),link(1)],[link(1),link(2,12,'BOOL')]]:
        try:verify(bad)
        except a.ToolError:pass
        else:raise AssertionError('bad path')
profile=dict(tags={f'P{j}':[j,'REAL'] for j in (1,2,3,4,12)})
def index(p,tags,args):
    assert tags==['P1','P12','P2','P3','P4']
    return 31000,{k:(dict(state='indexed',first_ms=18000,last_ms=31000),k) for k in tags}
def raw(args,k,typ,start,end,paged):
    assert (start,end,paged)==(20000,30000,True)
    return ([dict(value=1,source_ms=25000,quality='good')] if k in good else []),False
with patch.object(a,'profile',return_value=profile),patch.object(a,'archive_index',index),\
     patch.object(a,'raw_points',side_effect=raw) as calls,patch.object(a,'observe',side_effect=lambda p,k,q:q({})):
    good={'P1','P12','P3'}
    evidence=verify(bundle)
    assert calls.call_count==5 and [x['confirmed'] for x in evidence['paths']]==['both','provider_only','signal_only']
    assert not evidence['signals_passed'] and evidence['trend_table_arguments'] is None
    good={'P1','P2','P3'}
    second=verify(bundle)
    assert second['signals_passed'] and not second['passed']
    good=set()
    assert all(r['confirmed']=='neither' for r in verify(bundle)['paths'])
    good=set(profile['tags'])
    assert verify(bundle)['trend_table_arguments']['end_ms']==30000
    del profile['tags']['P4']
    try:verify(bundle)
    except a.ToolError:pass
    else:raise AssertionError('missing provider accepted')
with patch.object(a,'archive_check',return_value=dict(connection='disconnected')):
    assert verify(bundle)==dict(connection='disconnected')
async def run():
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    async with connect(profile='runtime') as (_,call):
        await call('runtime_archive_paths',**view['path_batches'][0],error='diagnostics disabled')
        await call('runtime_archive_paths',paths=[link(4,4).model_dump()],error='self link')
asyncio.run(run())
print('PASS path selection, source deduplication, four outcomes, missing alias, disconnect and stdio')
