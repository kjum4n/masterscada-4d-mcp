"""Report input retargeting requires a separate, explicitly scoped plan."""
import sys,asyncio
from unittest.mock import patch
from contextlib import nullcontext
from client import connect,entry
sys.path.insert(0,str(entry.parent))
import native_workspace as w

def reject(fn):
    try:fn()
    except w.p.ToolError:return
    raise AssertionError('unexpected provider change')

def doc(link):
    return dict(report=5,sources=[dict(name='Meters',columns=[
        dict(name='Volume',link=link,kind='MsArchiveBindedColumn',numeric=True),
        dict(name='Other',link=4,kind='MsArchiveBindedColumn',numeric=True)])],components=[dict(text='{Meters.Volume}')])
before=doc(2)
move=w.ColumnMove(source='Meters',column='Volume',current_signal=2,signal=3)
mode='direct_provider'
assert w.predicted_columns(before,[move],mode)==doc(3) and before==doc(2)
for items,kind in [([move],'permutation'),([move],'other'),([move,move],mode),
                   ([move.model_copy(update=dict(current_signal=4))],mode)]:
    reject(lambda:w.predicted_columns(before,items,kind))
def call(job,cmd,req):
    body=req['report_wires']
    assert body['direct_provider'] and body['report']==5
    return body['moves']
audit=dict(issue_count=0,use_count=1,uses=[dict(column='Meters.Volume')],unchecked=[],unchecked_count=0,truncated=False)
with patch.object(w.store,'editor_lock',return_value=nullcontext()),patch.object(w,'active',return_value=dict(files={},rows=[])),\
     patch.object(w.n,'directory',return_value=None),patch.object(w.n,'scratch',return_value=nullcontext('after')),\
     patch.object(w,'references',return_value=audit),patch.object(w.store,'invoke',side_effect=call),\
     patch.object(w,'bundle') as read,patch.object(w.n,'publish') as save:
    read.side_effect=[[dict(data=before)],[dict(data=doc(3))]]
    plan=w.rewire_report('prev',5,[move],mode=mode)
    assert not plan['saved'] and plan['mode']==mode and plan['impact']['uses'][0]['new_signal']==3
    token=plan['plan_id']
    reject(lambda:w.rewire_report('prev',5,[move],token))
    reject(lambda:w.rewire_report('prev',5,[move.model_copy(update=dict(signal=4))],token,mode))
    read.side_effect=[[dict(data=before)],[dict(data=dict(doc(3),components=[]))]]
    reject(lambda:w.rewire_report('prev',5,[move],token,mode))
    save.assert_not_called()
    read.side_effect=[[dict(data=before)],[dict(data=doc(3))]]
    assert w.rewire_report('prev',5,[move],token,mode)['saved']
    save.assert_called_once()
async def run():
    async with connect(profile='reports') as (_,call):
        await call('native_report_rewire_plan',expected_revision='test',report=5,moves=[],mode=mode,error='select 1..24')
        await call('native_report_rewire_apply',expected_revision='test',report=5,moves=[],mode=mode,plan_id='bad',error='select 1..24')
asyncio.run(run())
print('PASS explicit provider mode, stale input, mode-bound plan, drift, publication and stdio')
