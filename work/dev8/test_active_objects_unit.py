"""Equal live labels with zero initial alarm numbers, filtered counts and scoped repeats."""
from pathlib import Path
from unittest.mock import patch
import asyncio,os,sys
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a

now=1700000000000
one,two='Test.One','Test.Two'
def row(parent,active=True,severity=8):
    return dict(clientHandle=1,fields=[active,'High level',severity,now if active else now+5,
                0 if active else 2,'Alarm',1 if active else 2,1,now,None,'',None,parent])
def send(method,**args):
    if method=='RefreshEvents':return {}
    if method=='CreateMonitoredEvents':
        assert args['items'][0]['fields'][-1]['name']=='EventFullObjectName'
        return dict(items=[dict(statusCode=0)])
    assert method=='PublishEvents'
    return dict(recs=batch,serverTime=now+10)
def observe(p,k,fn):
    assert k=='Event'
    return fn({})
def run(**opts):
    with patch.object(a,'monotonic',side_effect=[1,3]):return a.alarms(**opts)
with patch.object(a,'profile',return_value={}),patch.object(a,'observe',side_effect=observe),\
     patch.object(a,'post',side_effect=send),patch.object(a,'sleep'):
    batch=[row(one),row(two)]
    result=run()
    assert len(result['active'])==2 and not result['ambiguous'] and 'object_path' not in result['active'][0]
    assert [r['object_path'] for r in run(object_path=one)['active']]==[one]
    batch.extend([row(two,severity=2),row(one,False),row(two,False)])
    legacy=run(seconds=1,min_severity=8)
    assert legacy['peak_active']==3 and legacy['count_scope']=='all_notifications'
    assert not legacy['active'] and len(legacy['events'])==4
    both=run(seconds=1,by_object=True,min_severity=8)
    assert both['count_scope']=='selected'
    assert both['peak_active']==2 and not both['active'] and both['updates']==4
    assert [e['active_count'] for e in both['events']]==[1,2,1,0]
    selected=run(seconds=1,object_path=two,min_severity=8)
    assert selected['peak_active']==1 and [e['object_path'] for e in selected['events']]==[two,two]
    batch=[row(one),row(None,False)]
    missing=run(seconds=1,object_path=one)
    assert missing['unresolved_objects']==1 and missing['active'][0]['object_path']==one
    batch=[row(one),row(one),row(two,False)]
    collision=run(seconds=1)
    assert collision['ambiguous']==1 and collision['unmatched_clears']==1

def pair(parent,num,delta):
    event=dict(message='High level',severity=8,object_path=parent,archive_alarm=num,active_since=a.instant(now+delta))
    return [dict(event,event='activated',event_ms=now+delta,timestamp=event['active_since']),
            dict(event,event='cleared',event_ms=now+delta+10,duration_ms=10)]
rows=pair(one,1,0)+pair(two,2,5)+pair(one,1,20)
for item in rows:
    if item['event']=='cleared':item['timestamp']=a.instant(item['event_ms'])
cycle_result=a.alarm_cycles(rows,dict(possibly_more=False),1,scoped=True)
assert cycle_result['paired_count']==3 and not cycle_result['partial']
assert sorted(c['archive_alarm'] for c in cycle_result['cycles'])==[1,1,2]
def repeat():
    return a.alarm_repeats(rows,dict(possibly_more=False),1,50,2,scoped=True)
assert repeat()['group_count']==2 and repeat()['groups_over_threshold']==1
assert repeat()['groups'][0]['shortest_clear_to_next_ms']==10
rows[1]['archive_alarm']=99
assert repeat()['groups'][0]['shortest_clear_to_next_ms'] is None
async def main():
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    async with connect(profile='runtime') as (_,call):
        await call('runtime_alarm_trace',object_path=' ',error='invalid archive object path')
        await call('runtime_active_alarms',object_path=' ',error='invalid archive object path')
        await call('runtime_alarm_repeats',interval_ms=100,object_path=' ',error='invalid archive object path')
if __name__=='__main__':
    asyncio.run(main())
    print('PASS equal labels, zero IDs, refresh and clear counts, ambiguous owners, repeats, gap identity and stdio')
