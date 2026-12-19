"""Test transport, event database errors and forecast independent of local clock."""
import json,os,sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a
def run(reply,**options):
    conf=dict(url=a.URL,project_id=a.store.DEMO_GUID,version='2',tags={'A':[1,'REAL']},**options)
    def post(method,**kw):
        if method=='GetArchiveItems':
            assert kw['items'][0]['itemId']==1
            return dict(serverTime=90000)
        if method=='GetArchivedEvents':
            assert kw['archiveId']==9 and kw['maxRecs']==1 and kw['startTime']==30000 and kw['endTime']==90000
            assert [f['name'] for f in kw['fields']]==['Time']
            assert not isinstance(reply,Exception) or str(reply)==f'GetEventsArchiveState_error_{0x80750000}'
            return dict(recs=[[89000]],continuationPoint='private')
        assert method=='GetEventsArchiveState' and kw==dict(sessionId=7,archiveId=9)
        if isinstance(reply,Exception):raise reply
        return reply
    with patch.dict(os.environ,{'MS4D_TRUSTED_TEST_HOST':'1','MS4D_DIAGNOSTIC_PROFILE':json.dumps(conf)}),patch.object(
        a,'post',post),patch.object(a,'observe',side_effect=lambda p,k,q:q(dict(sessionId=7))):
        return a.event_archive_state()
for args in [{},dict(event_archive=True),dict(event_archive=-1),dict(event_archive='9'),dict(event_archive=2**63)]:
    try:run({},**args)
    except a.ToolError:pass
    else:raise AssertionError('unconfigured archive')
def review(**kw):return run(kw,event_archive=9)
assert review()['archive_connection']=='unknown'
unsupported=run(a.Fault(f'GetEventsArchiveState_error_{0x80750000}'),event_archive=9)
assert unsupported['method_status']=='BadMethodInvalid' and unsupported['read']=='record_observed'
assert unsupported['latest_age_ms']==1000 and unsupported['forecast']=='unknown' and 'private' not in str(unsupported)
ok=review(errorConnectionCode=0,currentArchiveSize=0,serverTime=2000,projectedArchiveOverflowDate=4500)
assert ok['size_bytes']==0 and ok['forecast']=='projected' and ok['remaining_ms']==2500
assert review(errorConnectionCode=0,serverTime=2000,projectedArchiveOverflowDate=2000)['forecast']=='due'
assert review(errorConnectionCode=0,serverTime=2000)['forecast']=='unknown'
assert review(errorConnectionCode=0,projectedArchiveOverflowDate=4500)['remaining_ms'] is None
for code in [0,5,None]:
    bad=review(errorConnectionText='private detail',errorConnectionCode=code,serverTime=2000,
               projectedArchiveOverflowDate=4500,dbName='private name')
    assert bad['archive_connection']=='error' and 'private' not in str(bad) and bad['forecast']=='unknown'
for field in ['errorConnectionCode','currentArchiveSize','projectedArchiveOverflowDate','serverTime','errorConnectionText']:
    try:review(**{field:True})
    except a.Fault:pass
    else:raise AssertionError(field)
for status in ['access_denied','http_error','GetEventsArchiveState_error_9']:
    result=run(a.Fault(status),event_archive=9)
    assert result['archive_connection']=='unknown' and result['method_error']==status
try:run(a.Fault('disconnected'),event_archive=9)
except a.Fault as exc:assert str(exc)=='disconnected'
else:raise AssertionError('transport disconnected')
p=dict(tags={'A':[1,'REAL']},event_archive=9)
with patch.object(a,'post',side_effect=[dict(serverTime=90000),{}]):
    assert a.probe_event_archive({},p,60)['read']=='empty_window'
for recs in [[[29999]],[[90001]],[[True]],[[80000,123]],[[89000],[88000]],None]:
    with patch.object(a,'post',side_effect=[dict(serverTime=90000),dict(recs=recs)]):
        try:a.probe_event_archive({},p,60)
        except a.Fault:pass
        else:raise AssertionError('unexpected archive row')
print('PASS event archive health, opt-in, clock, redaction, missing forecast, invalid fields and method errors')
