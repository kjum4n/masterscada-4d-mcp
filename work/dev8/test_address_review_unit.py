import asyncio,sys
from pathlib import Path
from unittest.mock import patch
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d
def row(i,v,new=None,owner=11,driver='opcua'):
    return dict(channel=i,owner=owner,driver=driver,address=v,proposed=new)
async def check():
    async with connect(profile='review') as (_,call):
        async def review(*r):return await call('address_map_review',rows=list(r))
        original='ns=1;s=Pump.A'
        target='ns=1;s=Pump.B'
        a=row(1,original,target)
        b=row(2,target)
        res=await review(a,b)
        assert res['blocked'] and res['after'][0]['channels']==[1,2] and 'Pump' not in str(res)
        assert (await review(a,row(2,target,original)))['valid']
        assert (await review(a,dict(b,owner=12)))['valid']
        assert (await review(a,row(2,target.lower())))['valid']
        assert (await review(row(1,'1.3.1','.1.3.2',driver='snmp'),row(2,'1.3.2',driver='snmp')))['blocked']
        guid='ns=2;g=abcdefab-0000-0000-0000-000000000000'
        duplicate=await review(row(1,guid,guid.replace('abcdefab','ABCDEFAB')),row(2,guid))
        assert not duplicate['valid'] and not duplicate['blocked'] and duplicate['equivalent']==[1]
        await call('address_map_review',rows=[a,a],error='duplicate or invalid')
        await call('address_map_review',rows=[row(1,'bad')],error='invalid channel address')
        await call('native_address_preview',expected_revision='x',ids=[1],prefix='a',replacement='b',neighbors=[1],error='duplicate or invalid')
asyncio.run(check())
def channel(i,v):
    return dict(driver='opcua',kind='channel',id=i,editable=['node_id'],values=dict(node_id=v),path=[i,3])
source=channel(1,'ns=2;s=A')
target=channel(2,'ns=2;s=B')
with patch.object(d,'operate',return_value=dict(items=[target,source])):
    conflict=d.address_preview('rev',[1],'ns=2;s=A','ns=2;s=B',[2])
    assert conflict['batch'] is None and conflict['review']['blocked']
    plan=d.address_preview('rev',[1],'ns=2;s=A','ns=2;s=C',[2])
    assert plan['review']['valid'] and not plan['batch']['allow_driver']
    assert [x['id'] for x in plan['batch']['items']]==[1]
print('PASS stdio address conflicts, neighbor reservation, swaps, equivalent OID and GUID values, case-sensitive strings')