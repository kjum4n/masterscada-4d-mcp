from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as api
profile={'tags':{'A':[1,'REAL'],'Flag':[2,'BOOL']}}
def rec(value,**kw):return dict(clientHandle=1,value=value,sourceTime=1000,**kw)
records=[rec(700),rec(500,type=1),rec(300,type=3),rec(False,type=10),rec(550,type=1,statusCode=0),rec(True,type=10)]
def fake(method,**params):
    if method=='CreateMonitoredDataItems':
        item=params['items'][0]
        assert item.get('withScaleParams')==item.get('withScaleActive')
        return dict(items=[dict(clientHandle=1,statusCode=0)])
    assert method=='PublishData'
    return dict(serverTime=1020,recs=records)
def request(scale):
    with patch.object(api,'profile',return_value=profile),patch.object(api,'observe',side_effect=lambda p,k,q:q({})),          patch.object(api,'post',side_effect=fake),patch.object(api,'monotonic',side_effect=[0,0,6]),patch.object(api,'sleep'):
        return (api.scale_read(['A'],1) if scale else api.read(['A']))['tags']['A']
data=request(True)
assert data['last']['value']==700 and data['last']['status_encoding']=='implicit_zero'
assert data['last']['quality_code'] is None and data['last']['timestamp_origin']=='unverified'
assert data['scale']['Hi']['value']==550 and data['scale']['Hi']['status_encoding']=='explicit'
assert data['scale']['ActiveHi']['value'] is True and data['scale']['Lo']['value']==300
assert data['activity']['ActiveHi']==dict(observed_true=True,observed_false=True)
assert 'ActiveLo' in data['unobserved'] and 'HiHi' in data['unobserved']
assert request(False)['samples'][0]['value']==700
assert api.published_point(rec(0,statusCode=None),'REAL',1000,10)['status_encoding']=='unknown'
records.append(rec(1,type=99))
try:request(True)
except api.Fault:pass
else:raise AssertionError('unknown scale field')
print('PASS thresholds and active flags distinct from process values, absent versus explicit status code')
