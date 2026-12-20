"""Test actual stdio routing, including attempts to invoke tools absent from each profile."""
from pathlib import Path
import os,sys,asyncio,subprocess
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import masterscada_mcp as m
from smoke import READ,OTHER
async def check():
    for profile,names in m.LIMITED_TOOLS.items():
        assert len(names)==len(set(names)) and set(names)<=READ and not set(names)&OTHER
        if profile=='runtime':assert set(names)=={k for k in READ if k.startswith('runtime_')}
        else:assert all(not k.startswith('runtime_') for k in names)
        async with connect(profile=profile) as (session,call):
            catalog=(await session.list_tools()).tools
            assert set(names)=={tool.name for tool in catalog}
            assert all(tool.annotations.read_only_hint for tool in catalog)
            for name in ('native_design_apply','report_schedule_enable','demo_apply_scenario',
                         'runtime_metrics' if profile=='review' else 'native_programs'):
                attempt=await session.call_tool(name,{})
                assert attempt.is_error and name in attempt.content[0].text
                assert 'unknown' in attempt.content[0].text.lower() or 'not found' in attempt.content[0].text.lower(),attempt.content[0].text
            if profile=='runtime':
                assert (await call('runtime_metrics'))['methods']=={}
                await call('runtime_status',error='diagnostics disabled')
            elif profile=='archives':
                assert set(names)=={x for x in READ if x.startswith('archive_')}
                await call('archive_overview',error='supply a data or event archive key')
                for name in ('runtime_status','archive_event_export','archive_duty_export','archive_export'):
                    await call(name,error='Unknown tool')
            else:
                result=await call('modbus_map_check',rows=[dict(name='A',data_type='INT',region='INPUT_REGISTERS',address=1)])
                assert result['valid']
            print('PASS stdio profile',profile,len(catalog),'no engineering writes or scheduler controls')
if __name__=='__main__':
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    os.environ.pop('MS4D_DIAGNOSTIC_PROFILE',None)
    asyncio.run(check())
    result=subprocess.run([sys.executable,'-B',str(entry),'--profile','incorrect'],input=b'',capture_output=True,timeout=30)
    assert result.returncode!=0 and not result.stdout
    print('PASS invalid profile cannot fall back to full')
