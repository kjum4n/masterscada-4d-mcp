"""Archive template validation and create-only semantics."""
import sys,asyncio
from unittest.mock import patch
from contextlib import nullcontext
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import native_design as d
def reject(fn):
    try:fn()
    except (d.p.ToolError,ValueError):return
    raise AssertionError('unsafe archive preset')
preset=d.ArchivePreset(name='Давление 1',min_ms=0,deadband=0.25)
fields=d.preset_request(preset)['items'][0]['fields']
assert set(fields)==set(d.RULES['archive'])
for change in [dict(name='A.B'),dict(name='=SUM'),dict(name='A '),dict(name='A\nB'),dict(name='1'),
               dict(deadband=float('inf')),dict(min_ms=4,max_ms=3),dict(min_ms=False),dict(on_change=1),
               dict(deadband=-1),dict(percent=True,deadband=101),dict(unknown=12)]:
    reject(lambda:d.preset_request(d.ArchivePreset(**dict(preset.model_dump(),**change))))
changes=dict(fields,max_ms=0,min_ms=2000)
assert d.preset_request(d.ArchivePreset(name='Changes',**changes))['items'][0]['fields']==changes
assert d.preset_request(d.ArchivePreset(name='Every',**dict(changes,on_change=False,all_samples=True)))
reject(lambda:d.preset_request(d.ArchivePreset(name='None',**dict(changes,on_change=False))))
def edit(**kw):
    return d.audit([dict(id=7,kind='archive',fields=kw)],
                   [dict(id=7,kind='archive',locked=[],before=fields,after=dict(fields,**kw))])
assert edit(max_ms=0)[0]['after']==0
reject(lambda:edit(max_ms=0,on_change=False))
assert edit(max_ms=0,on_change=False,all_samples=True)
row=dict(id=4,name=preset.name,scope='library',kind='archive',before=dict(fields,min_ms=500),after=fields,
         consumers=[],links=[],locked=[])
existing=dict(row,before=fields)
with patch.object(d.store,'editor_lock',return_value=nullcontext()),patch.object(d.w,'active',return_value=dict(files={},rows=[])),\
     patch.object(d.n,'directory',return_value=None),patch.object(d.n,'scratch',return_value=nullcontext('next')),\
     patch.object(d.store,'invoke') as invoke,patch.object(d.n,'publish') as publish:
    invoke.side_effect=[dict(created=True,rows=[row]),[existing]]*2
    preview=d.archive_preset('r',preset)
    assert preview['action']=='create' and not preview['saved']
    token=preview['plan_id']
    reject(lambda:d.archive_preset('another',preset,token))
    publish.assert_not_called()
    saved=d.archive_preset('r',preset,token)
    assert saved['saved'] and saved['template']['values']==fields
    assert publish.call_args.kwargs['design_summary']['fields']=={'archive':{'create':1}}
    invoke.side_effect=[dict(created=False,rows=[existing])]
    same=d.archive_preset('r',preset,token)
    assert not same['saved'] and same['action']=='unchanged'
    for wrong in [dict(existing,name='Different'),dict(existing,scope='system'),
                  dict(existing,after=dict(fields,max_ms=2)),row]:
        invoke.side_effect=[dict(created=False,rows=[wrong])]
        reject(lambda:d.archive_preset('r',preset,token))
    invoke.side_effect=[dict(created=True,rows=[row]),[dict(existing,links=['extra'])]]
    reject(lambda:d.archive_preset('r',preset,token))
    publish.assert_called_once()
async def test():
    async with connect(profile='design') as (_,call):
        await call('native_archive_template_plan',expected_revision='demo',
                   preset=dict(name='None',max_ms=0,on_change=False),error='without periodic writes')
        await call('native_archive_template_plan',expected_revision='demo',preset=dict(name='A/B'),error='invalid archive')
        await call('native_archive_template_apply',expected_revision='demo',preset=dict(name='A',max_ms=1),
                   plan_id='abc',error='period order')
asyncio.run(test())
print('PASS archive template scope, existing name, verification, journal, rollback on drift, stdio')
