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
other=deepcopy(after)
other['sources'][0]['columns'][0]['link']=999
assert er.schema(after)==er.schema(other)
reject(lambda:er.audit(before,other,edit))
other=deepcopy(after)
other['components'][1]['text']='tamper'
reject(lambda:er.audit(before,other,edit))
reject(lambda:er.extract(after,['Formula'],[],[],[]))
for expr in ['(History.Reading > 1) || (History.Reading <= 9)','(History.Reading >= Other)','(History.Reading == 0);','{History.Read()}']:
    other=deepcopy(after)
    other['bands'][0]['filters'][0]['expression']=expr
    reject(lambda:er.conditions(other,'Samples'))
for patch in (dict(captions={'Label':'{Formula}'}),dict(captions={'Label':'=1+1'}),
              dict(archives=[dict(source='History',start='2024-02-29T00:00:00')]),
              dict(archives=[dict(source='History',reset=True,interval=3)]),
              dict(bands=seed['bands']*2),dict(parameters={'McpMinimum':20}),
              dict(parameters={'X':float('inf')}),dict(unknown=1),
              dict(bands=[dict(band='Samples',filters=[dict(column='Reading + 1',op='EqualTo',value=2)])])):
    reject(lambda:er.validate(er.Patch.model_validate(dict(seed,**patch))))
for op,symbol in zip(er.OPS,['==','!=','>','>=','<','<=']):
    t=deepcopy(after)
    t['bands'][0]['filters'][0]['expression']=f'(History.Reading {symbol} -1.25)'
    clause=er.conditions(t,'Samples')[0]
    assert clause.op==op and clause.value==-1.25
async def main():
    async with connect() as (s,c):
        verify_tools((await s.list_tools()).tools)
        args=dict(expected_revision='invalid',report=1)
        await c('native_report_filter_test',**args,band='Samples',error='Runtime disabled')
        await c('native_report_edit_apply',**args,edit=dict(seed,captions={'Label':'{expression}'}),plan_id='x',error='literal captions')
        if not er.store.lab.exists():
            await c('native_report_edit_plan',**args,edit=seed,error='Prepare the isolated')
asyncio.run(main())
print('PASS existing reports, filters, literal dates, projections, transfer guards, binding integrity and stdio')
