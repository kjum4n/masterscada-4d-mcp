"""Verify the offline editing profiles and discovery options via the public entry point."""
import sys,json,subprocess,asyncio,os
from client import connect,entry
from smoke import READ,OTHER
sys.path.insert(0,str(entry.parent))
import masterscada_mcp as m
def cli(*args,fail=False):
    r=subprocess.run([sys.executable,'-B',str(entry),*args],input=b'',capture_output=True,timeout=50)
    if fail:
        assert r.returncode and not r.stdout
        return
    assert not r.returncode,r.stderr[-300:]
    return json.loads(r.stdout)
async def check():
    expected={'logic':('native_patch_apply','native_design_apply'),
              'objects':('native_object_apply','native_report_edit_apply'),
              'reports':('native_report_flow_apply','native_object_apply'),
              'design':('native_design_apply','native_patch_apply')}
    assert set(expected)==set(m.EDITOR_TOOLS)
    full={t.name:t for t in await m.server.list_tools()}
    assert set(full)==READ|OTHER
    for profile,(allowed,missing) in expected.items():
        async with connect(profile=profile) as (session,call):
            catalog=(await session.list_tools()).tools
            names={t.name for t in catalog}
            assert allowed in names and missing not in names and 'native_restore_apply' in names
            assert len(names)==len(m.EDITOR_TOOLS[profile]) and names==set(m.EDITOR_TOOLS[profile])
            assert not any(n.startswith(('runtime_','report_schedule_')) or n.endswith('_test') for n in names)
            for t in catalog:
                assert t.input_schema==full[t.name].input_schema and t.annotations==full[t.name].annotations
                assert bool(t.annotations and t.annotations.read_only_hint)==(t.name in READ)
            for forbidden in (missing,'runtime_status','report_schedule_enable','native_logic_test'):
                result=await session.call_tool(forbidden,{})
                assert result.is_error and forbidden in result.content[0].text
                assert any(k in result.content[0].text.lower() for k in ['unknown','not found'])
            if profile=='logic':assert await call('demo_st_catalog')
            if profile=='design':assert await call('native_design_schema')
            if profile=='reports':await call('native_report_sources',expected_revision='x',report=0,error='positive report ID')
            if profile=='objects':await call('native_instance_settings_preview',expected_revision='x',template_id=0,
                                             parameters=[1],targets=[2],error='select positive IDs')
            print('PASS offline editor profile',profile,len(names),'tools, matching schemas and annotations')
    import re
    public=(entry.parent.parent/'README.md').read_text(encoding='utf-8')
    documented=re.findall(r'^\| `--profile ([a-z]+)` \| ([0-9]+) \|',public,re.M)
    scopes=dict(**m.EDITOR_TOOLS,**m.LIMITED_TOOLS,bench=m.BENCH_TOOLS,full=full)
    assert len(documented)==len(scopes) and {k:int(v) for k,v in documented}=={k:len(v) for k,v in scopes.items()}
    assert all(len(set(names))==len(names) for names in scopes.values())
    print('PASS documented profile counts and unique registrations')
    summary=cli('--list-tools')
    assert summary['profile']=='full' and summary['total']==len(full)
    assert {t['name'] for t in summary['tools'] if t['read_only']}==READ
    reduced=cli('--profile','review','--list-tools')
    assert {t['name'] for t in reduced['tools']}==set(m.LIMITED_TOOLS['review'])
    schema=cli('--profile','objects','--tool-help','native_object_apply')
    assert schema['name']=='native_object_apply' and 'plan_id' in schema['inputSchema']['required']
    cli('--profile','objects','--tool-help','runtime_status',fail=True)
    cli('--profile','review','--tool-help','native_object_apply',fail=True)
    cli('--tool-help','',fail=True)
    cli('--list-tools','--tool-help','demo_status',fail=True)
    print('PASS JSON discovery, absent tools rejected, full catalog and required fields')
if __name__=='__main__':
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    os.environ.pop('MS4D_DIAGNOSTIC_PROFILE',None)
    asyncio.run(check())