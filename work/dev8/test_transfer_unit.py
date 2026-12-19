"""Synthetic report metadata, never an installed project."""
from pathlib import Path
from copy import deepcopy
import asyncio,json,sys
from client import connect
from smoke import verify_tools
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import existing_reports as er

def reject(f):
    try:f()
    except (er.p.ToolError,ValueError):return
    raise AssertionError('unsafe edit accepted')

seed=json.loads(Path(__file__).with_name('report_patch_example.json').read_bytes())
before=dict(pages=1,report=1,
    components=[dict(name='Label',kind='StiText',parent='Title',editable=True,text='Old'),
                dict(name='Formula',kind='StiText',parent='Body',editable=False,text='{History.Reading}')],
    sources=[dict(name='History',kind='MsArchiveSource',columns=[dict(name='Reading',link=123,type='Single',kind='MsArchiveBindedColumn',numeric=True)],
                  parameters=[dict(key=k,expression='') for k in ('startTime','endTime','resampleInterval')])],
    bands=[dict(name='Samples',source='History',filters=[],enabled=True,mode='And')],variables=[])
seed['schema_id']=er.schema(before)
edit=er.Patch.model_validate(seed)
er.validate(edit)
after=deepcopy(before)
after['components'][0]['text']=seed['captions']['Label']
after['variables']=[dict(name='McpMinimum',editable=True,prompt=True,value='10.5')]
for p,v in zip(after['sources'][0]['parameters'],['new DateTime(2024, 2, 29, 20, 0, 0)','new DateTime(2024, 3, 1, 4, 0, 0)','1']):p['expression']=v
after['bands'][0]['filters']=[dict(item='Expression',expression='(History.Reading > McpMinimum) && (History.Reading <= 20)')]
assert len(er.audit(before,after,edit))==6 and not er.audit(after,after,edit)
assert er.extract(after,['Label'],['History'],['Samples'],[])==edit.model_dump(exclude_none=True)
assert er.extract(before,[],['History'],[],[])['archives'][0]['reset']

import native_workspace as workspace
REV='a'*32
def snapshot(data,rid):
    return dict(deepcopy(data),report=rid,revision=REV,schema_id=er.schema(data))
async def main():
    src=snapshot(after,1)
    dst=snapshot(before,2)
    other=snapshot(after,3)
    dst['sources'][0]['columns'][0]['link']=456
    args=dict(expected_revision=REV,source=1,targets=[2,3],selection=dict(captions=['Label'],archives=['History'],bands=['Samples']),snapshots=[dst,src,other])
    async with connect() as (_,call):
        data=await call('native_report_template_preview',**args)
        assert not data['blocked'] and [r['state'] for r in data['targets']]==['ready','unchanged']
        assert len(data['targets'][0]['changes'])==3
        spec=workspace.Batch.model_validate(data['batch'])
        assert [x.report for x in spec.targets]==[2] and spec.targets[0].edit==edit
        assert 'link' not in json.dumps(data['batch'])
        async def check():
            return await call('native_report_reference_check',expected_revision=REV,report=2,snapshot=dst)
        assert (await check())['uses']==[dict(component='Formula',column='History.Reading',signal=456)]
        dst['components'][1]['text']='{Avg(History.Reading)} {Sum( History.Reading )}'
        review=await check()
        assert [x['aggregate'] for x in review['uses']]==['Avg','Sum'] and not review['unchecked_count']
        dst['components'][1]['text']='{History.Reading}'*201
        page=dict(expected_revision=REV,report=2,snapshot=dst)
        first=await call('native_report_reference_check',**page,signal=456)
        assert len(first['uses'])==200 and first['use_count']==201 and first['next_offset']==200
        tail=await call('native_report_reference_check',**page,signal=456,offset=first['next_offset'])
        assert len(tail['uses'])==1 and tail['next_offset'] is None
        absent=await call('native_report_reference_check',**page,signal=123)
        assert absent['total_uses']==201 and not absent['uses']
        await call('native_report_reference_check',**page,limit=201,error='invalid reference page')
        dst['components'][1]['text']='{Sum(History.Missing)} {Avg(History.Reading + 2)}'
        review=await check()
        assert review['issues'][0]['code']=='unresolved_reference' and review['unchecked_count']==1
        dst['components'][1]['text']='{History.Missing} {History.Reading + 2}'
        verdict=await check()
        assert verdict['issues'][0]['code']=='unresolved_reference' and verdict['unchecked_count']==0
        assert verdict['uses'][0]['arithmetic'] and verdict['uses'][0]['signal']==456
        assert (await call('native_report_template_preview',**args))['batch'] is None
        dst['components'][1]['text']='{History.Reading}'
        other['sources'][0]['columns'][0]['link']=None
        blocked=await call('native_report_template_preview',**args)
        assert blocked['blocked'] and blocked['batch'] is None and blocked['targets'][1]['state']=='broken_bindings'
        other['pages']=2
        await call('native_report_template_preview',**args,error='schema changed')
        other['schema_id']=er.schema(other)
        assert (await call('native_report_template_preview',**args))['targets'][1]['state']=='incompatible'
        other['revision']='b'*32
        await call('native_report_template_preview',**args,error='revision or schema')
        print('PASS template preview and formula binding diagnostics through stdio')
asyncio.run(main())
