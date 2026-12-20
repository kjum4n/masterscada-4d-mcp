"""Local host snapshot with synthetic service states and real stdio profile rules."""
import asyncio,os,sys
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import demo_bench as bench
import demo_store as store
import masterscada_mcp as ms

def conn(port,state):return NS(laddr=NS(port=port),status=state)
osinfo=Mock()
osinfo.process_iter.return_value=[NS(info=dict(name='MPLC.EXE'))]
assert bench.availability(osinfo)==('already_running',[])
osinfo.net_connections.assert_not_called()
osinfo.process_iter.return_value=[]
osinfo.net_connections.return_value=[conn(8045,'TIME_WAIT'),conn(58141,'FIN_WAIT2'),conn(8046,'LISTEN')]
assert bench.availability(osinfo)==('clear',[])
osinfo.net_connections.return_value.extend([conn(58143,'NONE'),conn(8045,'ESTABLISHED'),conn(58143,'NONE')])
assert bench.availability(osinfo)==('occupied',[8045,58143])
osinfo.net_connections.side_effect=PermissionError()
assert bench.availability(osinfo)==('unknown',[])
with patch.dict(os.environ,{'MS4D_TRUSTED_TEST_HOST':'1'}),patch.dict(sys.modules,{'psutil':None}):
    out=bench.preflight(store)
    assert out['service_state']=='psutil_missing' and not out['preflight_passed']
    assert not out['started'] and not out['busy_ports']
async def session():
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    async with connect(profile='bench') as (client,call):
        items=(await client.list_tools()).tools
        assert len(items)==len(ms.BENCH_TOOLS)==10
        assert {i.name for i in items if not (i.annotations and i.annotations.read_only_hint)}=={'native_sequence_test','native_logic_test'}
        result=await call('bench_preflight')
        assert result['blockers']==['opt_in'] and not result['started'] and not result['preflight_passed']
        assert result['service_state']=='not_requested' and result['busy_ports']==[]
        for method in ['native_edit_apply','native_restore_apply','demo_apply','runtime_watch','report_schedule_run_due']:
            response=await client.call_tool(method,{})
            assert response.is_error and any(x in response.content[0].text.lower() for x in ['unknown','not found'])
        await call('native_logic_test',expected_revision='test',program_id=1,error='Runtime disabled')
        await call('native_sequence_test',expected_revision='test',program_id=1,frames=[],plan_id='test',error='Runtime disabled')
asyncio.run(session())
print('PASS local port and process guards, missing dependency, opt-in, bench profile isolation via stdio')
