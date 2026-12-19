"""Archive binding contracts. No editor required."""
import sys,asyncio
from pathlib import Path
from copy import deepcopy
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d
from client import connect

before=dict(id=1,name='Pressure',parent=7,type='REAL',enabled=False,template=0,
            template_name=None,local_template=False,links=['read'])
after=dict(before,enabled=True,template=10,template_name='Sample',local_template=True)
req=dict(id=1,expected_enabled=False,expected_template=0,enabled=True,template=10)
payload=dict(before=[before],after=[after],changed=True)
assert [x['field'] for x in d.verify_archives([req],payload)]==['enabled','template']
assert d.verify_archives([dict(id=1)],dict(before=[before],after=[before],changed=False))==[]
for bad in [dict(links=[]),dict(parent=8),dict(template=20),dict(local_template=False),dict(enabled=False)]:
    try:d.verify_archives([req],dict(payload,after=[dict(after,**bad)]))
    except d.p.ToolError:pass
    else:raise AssertionError('bad readback')
for bad in [dict(expected_enabled=True),dict(expected_template=8)]:
    try:d.verify_archives([dict(req,**bad)],payload)
    except d.p.ToolError:pass
    else:raise AssertionError('stale archive values')
async def test():
    async with connect() as (_,call):
        rev='a'*32
        await call('native_signal_archives',expected_revision=rev,ids=[2,2],error='duplicate')
        await call('native_signal_archive_plan',expected_revision=rev,targets=[dict(req,enabled=False)],error='preserves template')
        print('PASS archive guards, stale data, links and readback')
asyncio.run(test())

import native_inspect as ni
wires=[(11,[dict(direction='display',property='ReferenceParameter',terminal=12,signal=1,widget=13),
            dict(direction='command',property='ReferenceParameter',terminal=14,signal=15,widget=16)])]
docs=[dict(report=17,sources=[dict(name='History',columns=[
    dict(kind='MsVariableColumn',name='Now',link=20),
    dict(kind='MsArchiveBindedColumn',name='Value',link=1),
    dict(kind='MsArchiveBindedColumn',name='NotBound',link=None),
    dict(kind='MsArchiveBindedColumn',name='External',link=77),
    dict(kind='MsArchiveBindedColumn',name='Active',link=4),
    dict(kind='MsArchiveBindedColumn',name='Default',link=5)])])]
out=ni.archive_coverage_rows(ni.archive_uses(wires,docs),{1:before,4:dict(after,id=4),5:dict(after,id=5,template=0)})
assert out['counts']==dict(disabled=2,configured=1,unbound=1,unsupported=1,enabled_without_template=1)
assert out['disabled_ids']==[1]
print('PASS screens and archive columns, skipped current variables and commands, deduplicated disabled inputs')
