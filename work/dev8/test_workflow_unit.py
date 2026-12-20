"""Verify that suggested steps exist and agree with the public MCP schemas."""
import asyncio,json,sys,subprocess,os
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import masterscada_mcp as m
from workflow_guide import GUIDES
from smoke import READ
profiles=dict(**m.LIMITED_TOOLS,**m.EDITOR_TOOLS,bench=m.BENCH_TOOLS)

def cli(*args):
    result=subprocess.run([sys.executable,'-B',str(entry),*args],capture_output=True,input=b'',timeout=30,check=True)
    return json.loads(result.stdout)

async def run():
    async with connect() as (session,call):
        actual={t.name:t for t in (await session.list_tools()).tools}
        catalog=await call('workflow_guide')
        assert len(catalog['matches'])==len(GUIDES)==len({r[0] for r in GUIDES})
        assert catalog==cli('--workflow')
        for key,_,_,tools,_ in GUIDES:
            result=await call('workflow_guide',query=key)
            plan=result['selected']
            assert [x['id'] for x in result['matches']]==[key]
            assert [s['tool'] for s in plan['steps']]==tools.split()
            assert plan['read_only']==all(t in READ for t in tools.split())
            assert set(plan['common_profiles'])=={k for k,v in profiles.items() if set(tools.split())<=set(v)}
            for s in plan['steps']:
                name=s['tool']
                assert s['read_only']==(name in READ)
                assert s['required']==actual[name].input_schema.get('required',[])
                assert s['profiles'] and set(s['profiles'])=={k for k,v in profiles.items() if name in v}
        assert not (await call('workflow_guide',query='group',read_only=True))['matches']
        assert (await call('workflow_guide',query='ЭКЗЕМПЛЯРОВ архивы'))['matches'][0]['id']=='instance_history'
        assert len((await call('workflow_guide',query='отчёты Excel'))['matches'])==3
        assert not (await call('workflow_guide',query='absent'))['matches']
        await call('workflow_guide',query='x'*121,error='120')
        assert (await call('runtime_metrics'))['methods']=={}
    limited=cli('--profile','archives','--workflow')
    assert all('archives' in x['common_profiles'] and x['read_only'] for x in limited['matches'])
    assert not cli('--profile','archives','--workflow','group')['matches']
    assert cli('--profile','reports','--workflow','group')['selected']['steps'][-1]['tool']=='archive_group_export'
    print('PASS workflow CLI and stdio, all steps and scopes agree, no Runtime methods called')

os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
os.environ.pop('MS4D_DIAGNOSTIC_PROFILE',None)
asyncio.run(run())
