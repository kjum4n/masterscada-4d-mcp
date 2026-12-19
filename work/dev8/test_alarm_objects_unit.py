"""Distinguish simultaneous equal messages. Keep unidentified parents out of grouped counts."""
import os,sys,csv,io,asyncio
from pathlib import Path
from unittest.mock import patch
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a

stamp=1700000000000
first,second='Objects.Line.Pump','Objects.Line.Pump2'
def cycle(name,number,ms=200):
    return [[False,'Pressure',4,stamp,stamp,False,1,name,number],
            [False,'Pressure',4,stamp+ms,stamp,False,2,name,number]]
rows=cycle(first,1)+cycle(second,2)+cycle(first,3,100)+cycle(None,4)+cycle('X'*513,5)
fixed=dict(seconds=2,end_ms=stamp+500)
def post(method,**kw):
    assert method=='GetArchivedEvents' and not kw['filter']
    assert [x['name'] for x in kw['fields'][-2:]]==['EventFullObjectName','AlarmId']
    assert kw['endTime']==stamp+501
    return dict(recs=rows)
def query(p,kind,fn):return dict(connection='connected',**fn({}))
def reject(fn):
    try:fn()
    except a.ToolError:return
    raise AssertionError('invalid request')
with patch.object(a,'profile',return_value={}),patch.object(a,'observe',side_effect=query),\
     patch.object(a,'post',side_effect=post),patch.object(a,'state',return_value='test'):
    def history(**args):return a.alarm_history(**fixed,**args)
    def journal(**args):return a.alarm_journal(**fixed,**args)
    stats=history(summary=True,by_object=True)
    assert stats['group_count']==2 and stats['matched']==6 and stats['unresolved_objects']==4
    assert [(g['object_path'],g['activated']) for g in stats['groups']]==[(first,2),(second,1)]
    cycles=history(cycles=True,by_object=True)
    assert cycles['paired_count']==3 and cycles['paired_only']['peak_concurrent']==3 and cycles['partial']
    assert cycles['unpaired_rows']['missing_key']==4
    assert {c['archive_alarm'] for c in cycles['cycles']}=={1,2,3}
    assert history(cycles=True,object_path=first)['paired_count']==2
    assert history(summary=True,object_path=first.lower())['matched']==0
    assert journal(object_path=first)['total']==4 and journal(by_object=True)['total']==10
    token=journal(object_path=second,limit=1)['next_cursor']
    reject(lambda:journal(object_path=first,limit=1,cursor=token))
    assert journal(object_path=second,limit=1,cursor=token)['rows'][0]['object_path']==second
    for bad in ['', 'trailing ', 'X'*513, 'a\nb']:reject(lambda:journal(object_path=bad))
    rows[:]=cycle(first,8)
    rows[1][-1]=9
    assert history(cycles=True,by_object=True)['paired_count']==0
    rows[:]=cycle('=unsafe',0)
    assert history(cycles=True,by_object=True)['unpaired_rows']['missing_key']==2
    csvdata=journal(by_object=True,output='csv_ru')['csv']
    parsed=list(csv.DictReader(io.StringIO(csvdata),delimiter=';'))
    assert all(r['object_path']=="'=unsafe" and r['archive_alarm']=='' for r in parsed)
async def check():
    os.environ.pop('MS4D_TRUSTED_TEST_HOST',None)
    async with connect(profile='runtime') as (_,call):
        for k in ['journal','cycles','summary']:
            await call('runtime_alarm_'+k,object_path=' ',error='invalid archive object path')
if __name__=='__main__':
    asyncio.run(check())
    print('PASS exact archived parent scope, equal messages, unknowns, mismatched archive IDs, CSV and cursors')
