"""Direct signal matrix guards and mode-scoped plans without an SDK."""
import sys,asyncio
from pathlib import Path
from copy import deepcopy
from datetime import datetime
from contextlib import nullcontext
from unittest.mock import patch
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import matrix as m

zone=int(datetime.now().astimezone().utcoffset().total_seconds()//60)
form=m.Form.model_validate(dict(period=dict(kind='day',date='2024-02-01',offset_minutes=zone),
    table=dict(name='DailyMeter',title='Line',measures=[dict(label='Pressure',unit='bar',op='mean'),
               dict(label='Flow',unit='m3',op='flow',method='step',per='minute',max_gap_seconds=30)],
               rows=[dict(name='A',group='Group',ids=[1,2]),dict(name='B',group='Group',ids=[3,4])])))
raw=dict(matrix=dict(report=90,columns=[10,11,12,13],parameters=[1,2,3,4]),
         sources=[dict(id=i,owner=7 if i<=2 else 8,enabled=[True,False,None,True][i-1],archive_template=9 if i<4 else None)
                  for i in range(1,5)])
def reject(fn):
    try:fn()
    except m.p.ToolError:return
    raise AssertionError('unsound result accepted')
result=m.direct_sources(raw,6,form.table)
assert not result['archiving_configured'] and [x['archiving'] for x in result['sources']]==['configured','disabled','unknown','no_template']
for k in ['mixed','order','duplicate','bad_length']:
    wrong=deepcopy(raw)
    if k=='mixed':wrong['sources'][1]['owner']=8
    if k=='order':wrong['matrix']['parameters'].reverse()
    if k=='duplicate':wrong['matrix']['columns'][0]=11
    if k=='bad_length':wrong['sources'].pop()
    reject(lambda:m.direct_sources(wrong,6,form.table))
def reply(job,method,args):
    return dict(created=False,result=raw if args['matrix']['object_signals'] else raw['matrix'])
with patch.object(m.store,'editor_lock',return_value=nullcontext()),patch.object(m.n,'head',return_value=dict(revision='v',files={})),\
     patch.object(m.n,'directory',return_value='copy'),patch.object(m.n,'scratch',return_value=nullcontext('stage')),patch.object(m.store,'invoke',side_effect=reply):
    default=m.native('plan','v',6,form)
    explicit=m.native('plan','v',6,form,source_mode='object_signals')
    assert 'sources' not in default and explicit['sources']==result['sources']
    assert default['plan_id']!=explicit['plan_id']
    reject(lambda:m.native('apply','v',6,form,explicit['plan_id']))
    reject(lambda:m.native('plan','v',6,form,source_mode='unbound'))
async def main():
    async with connect(profile='reports') as (session,call):
        catalog={t.name:t for t in (await session.list_tools()).tools}
        for op in ['plan','read','apply']:
            schema=catalog['native_matrix_'+op].input_schema
            assert schema['properties']['source_mode']['default']=='archive_columns'
            assert 'object_signals' in schema['properties']['source_mode']['enum']
if __name__=='__main__':
    asyncio.run(main())
    print('PASS archive flags, row ownership, direct columns, digest separation and reports profile')
