"""Instance data with matching counts but different time, status or sample payload."""
import asyncio,shutil,sys,tempfile,sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import client
sys.path.insert(0,str(client.entry.parent))
import runtime_online as rt
import archive_receipt as ar
tags={'FlowA':[11,'REAL'],'RunB':[21,'BOOL'],'SpeedB':[22,'INT'],'Direct':[44,'INT']}
profile=dict(project_id=rt.store.DEMO_GUID,version='5',tags=tags,
             instance_archives={'FlowA':[1,'Flow'],'RunB':[2,'State'],'SpeedB':[2,'Speed']})
times=[2100,2800]
values={11:[2.5,4.125],21:[True,False],22:[1,-1]}
def respond(method,**kw):
    if method=='GetArchiveItems':
        item=kw['items'][0]
        ident={'Flow':11,'State':21,'Speed':22}[item['path']]
        return dict(serverTime=4000,items=[dict(type=item['type'],statusCode=0,archiveItemId=ident,startTime=2000,endTime=3000)])
    assert method=='HistoryReadRaw'
    key=kw['data'][0]['archiveItemId']
    return dict(data=[dict(archiveItemId=key,values=[[t,v,0] for t,v in zip(times,values[key])])])
with patch.object(rt,'profile',return_value=profile),patch.object(rt,'observe',side_effect=lambda p,m,f:f({})),patch.object(rt,'post',side_effect=respond):
    expected=[rt.ArchiveInput(id=i,type=t) for i,t in tags.values()]
    try:rt.archive_check(expected,3,1,None,include_receipt=True)
    except rt.ToolError:pass
    else:raise AssertionError('expected instance restriction')
    receipt=rt.archive_check(expected[:3],3,2,None,include_receipt=True)['receipt']
    assert 'receipt' not in rt.archive_check(expected[:3],3,3,None,include_receipt=True)
    assert 'receipt' not in rt.archive_check(expected[:3],3,2,None)
assert ar.encode(1,'BOOL')==True and ar.encode(2,'BOOL') is None and ar.encode(-32769,'INT') is None
assert ar.encode(1.25,'DINT') is None and ar.encode(1e40,'REAL') is None
assert ar.encode(1.000000001,'REAL')==ar.encode(1,'REAL') and ar.encode(1.000000001,'LREAL')!=ar.encode(1,'LREAL')
async def run(tmp):
    target=tmp/'outputs'
    target.mkdir()
    for f in client.entry.parent.glob('*.py'):shutil.copyfile(f,target/f.name)
    folder=tmp/'work/dev8/lab/archives'
    folder.mkdir(parents=True)
    path=folder/'sample.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""create table sys_props(name,value);
            insert into sys_props values('SchemeVersion','6');
            create table items(id,itemid,name,first_time,last_time,path);
            create table data_raw(archive_itemid,layer,source_time,value,status_code);
            create table skipped_data_regions(archive_itemid,layer,t_start,t_end);""")
        db.execute("insert into sys_props values('ProjectID2',?)",(profile['project_id'],))
        for alias,(owner,field) in profile['instance_archives'].items():
            ident=tags[alias][0]
            db.execute('insert into items values(?,?,?,null,null,?)',(100+ident,owner,alias,field))
            for t,v in zip(times,values[ident]):
                db.execute('insert into data_raw values(?,0,?,?,0)',(100+ident,116444736000000000+t*10000+9999,v))
        db.commit()
    def change(sql):
        with closing(sqlite3.connect(path)) as db:db.execute(sql);db.commit()
    with patch.object(client,'entry',target/client.entry.name):
        async with client.connect(profile='review') as (_,call):
            async def verify(**kwargs):
                pin=(await call('archive_items',archive='sample'))['archive_sha256']
                return await call('archive_instance_verify',**dict(dict(archive='sample',archive_sha256=pin,receipt=receipt),**kwargs))
            good=await verify()
            assert good['passed'] and len(good['checks'])==3
            frag=dict(tags={k:v for k,v in tags.items() if k!='Direct'},instance_archives=profile['instance_archives'])
            async def review(fragment=frag,**opts):
                request=dict(archive='sample',archive_sha256=good['archive_sha256'],fragment=fragment,reference=frag)
                return await call('archive_instance_preflight',**dict(request,**opts))
            assert (await review())['passed']
            incomplete=await review(dict(frag,instance_archives={}))
            assert not incomplete['passed'] and all(r['issues']==['missing_location'] for r in incomplete['checks'])
            invalid=dict(frag,instance_archives=dict(frag['instance_archives'],FlowA=[11,'Flow']))
            assert (await review(invalid))['checks'][0]['issues']==['owner_is_live_id','missing_field','location_changed']
            duplicate=dict(frag,tags=dict(frag['tags'],RunB=[11,'REAL']))
            assert (await review(duplicate))['checks'][1]['issues']==['duplicate_live_id','tag_changed']
            await review(reference=duplicate,error='invalid reference')
            await review(dict(frag,tags={'Bad':[True,'REAL']}),error='tags')
            await review(dict(frag,instance_archives={'Bad':[2,'Flow.X']}),error='instance_archives')
            await review(dict(frag,url='unused'),error='url')
            await verify(receipt=dict(receipt,start_ms=1100),error='receipt changed')
            change("insert into items values(111,999,'Other',null,null,'Spare')")
            overlap=await verify()
            assert not overlap['passed'] and overlap['checks'][0]['issues']==['ambiguous_archive_id']
            assert all(r['passed'] for r in overlap['checks'][1:])
            duplicate=await review(archive_sha256=overlap['archive_sha256'])
            assert duplicate['checks'][0]['issues']==['ambiguous_archive_id']
            change("delete from items where itemid=999")
            assert (await verify())['passed']
            change('update data_raw set value=value+1 where archive_itemid=111')
            change('update data_raw set source_time=source_time+10000 where archive_itemid=121')
            change('update data_raw set status_code=1 where archive_itemid=122')
            await verify(archive_sha256=good['archive_sha256'],error='archive changed')
            bad=await verify()
            assert not bad['passed'] and [c['issues'] for c in bad['checks']]==[['value_mismatch'],['time_mismatch'],['quality_mismatch']]
            change('insert into data_raw select * from data_raw where archive_itemid=111')
            change("update items set path='state' where id=121")
            change('insert into skipped_data_regions values(122,0,0,116444736050000000)')
            rows=(await verify())['checks']
            assert 'ambiguous_millisecond' in rows[0]['issues'] and 'missing_field' in rows[1]['issues'] and 'skipped_region' in rows[2]['issues']
            change("update sys_props set value='different' where name='ProjectID2'")
            await verify(error='different archive project')
with tempfile.TemporaryDirectory() as tmp:asyncio.run(run(Path(tmp).resolve()))
print('PASS instance receipts, changed values, time and quality, duplicate stamps, skipped regions, project and SHA pins')
