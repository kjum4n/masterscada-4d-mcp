"""Closed trends via a synthetic local stdio installation."""
import asyncio,sqlite3,shutil,tempfile,client
from pathlib import Path
from xml.etree import ElementTree as ET
from contextlib import closing
from unittest.mock import patch

async def run(tmp):
    target=tmp/'outputs'
    target.mkdir()
    for f in client.entry.parent.glob('*.py'):shutil.copyfile(f,target/f.name)
    folder=tmp/'work/dev8/lab/archives'
    folder.mkdir(parents=True)
    db=folder/'station.db'
    start=(11644473600+1735689600)*10000000
    hour=3600*10000000
    with closing(sqlite3.connect(db)) as con:
        con.executescript("""create table sys_props(name,value);
        insert into sys_props values('SchemeVersion','6'),('ProjectID2','test');
        create table data_raw(archive_itemid,layer,source_time,value,status_code);
        create table skipped_data_regions(archive_itemid,layer,t_start,t_end);
        create table items(id,itemid,name,first_time,last_time);
        insert into items values(1,10,'Pressure',null,null),(2,20,'Level',null,null),(3,30,'Missing',null,null);""")
        def add(k,delta,v,status=0):
            con.execute('insert into data_raw values(?,0,?,?,?)',(k,start+delta,v,status))
        add(1,-1,-1000)
        add(1,12*hour,1000)
        for i in range(12):
            add(2,i*hour,3)
            if i==7:continue
            add(1,i*hour,5+i%4)
            add(1,i*hour+hour//2,24 if i==5 else 6+i%4)
            add(1,i*hour+hour-1,4+i%4)
        add(1,3*hour,500)
        add(1,4*hour+5,510,3)
        add(1,8*hour+6,505,0x00A80000)
        con.execute('insert into skipped_data_regions values(1,0,?,?)',(start+9*hour,start+10*hour-1))
        con.commit()
    with patch.object(client,'entry',target/client.entry.name):
        async with client.connect(profile='review') as (_,call):
            digest=(await call('archive_items',archive='station'))['archive_sha256']
            period=dict(kind='shift',date='2025-01-01',offset_minutes=600,start='10:00',hours=12)
            pens=[dict(archive_id=1,label='Давление',unit='бар'),dict(archive_id=2,label='Уровень',unit='м'),
                  dict(archive_id=3,label='Резерв')]
            async def show(**opts):
                return await call('archive_trend_set',**dict(dict(archive='station',archive_sha256=digest,
                                    period=period,pens=pens,bins=12),**opts))
            data=await show()
            a,b,c=data['pens']
            assert a['maximum']['value']==24 and a['minimum']['value']==4 and a['empty_bins']==1
            assert a['duplicate_records']==2 and a['shutdowns']==a['invalid']==a['skipped_regions']==1
            assert a['buckets'][5]['maximum']==24 and a['buckets'][5]['last']==5
            assert a['buckets'][9]['skipped'] and not a['buckets'][10]['skipped']
            assert b['minimum']['value']==b['maximum']['value']==3 and c['good']==0
            assert data['edges'][0].endswith('10:00:00.000000+10:00') and len(data['edges'])==13
            grid=await show(output='coverage',min_good=2)
            x,y,z=grid['pens']
            assert grid['peak_zero_channels']==2 and grid['all_zero_bins']==0
            assert x['states'][3:5]==['mixed','mixed'] and x['states'][7:10]==['empty','shutdown','skipped']
            assert y['counts']=={'sparse':12} and z['counts']=={'empty':12}
            assert ET.fromstring(grid['svg']).tag.endswith('svg') and 'Покрытие архива' in grid['svg']
            two=await show(output='coverage',pens=[pens[0],pens[2]])
            assert two['all_zero_bins']==1 and len(two['zero_good_runs'])==3
            assert two['zero_good_runs'][1]['ids']==[1,3] and two['zero_good_runs'][1]['bins']==1
            assert two['zero_good_runs'][1]['start']==two['edges'][7] and two['zero_good_runs'][1]['stop_exclusive']==two['edges'][8]
            escaped=await show(output='coverage',pens=[dict(pens[0],label='<svg>&')])
            assert '<svg>&' not in escaped['svg'] and '&lt;svg&gt;&amp;' in escaped['svg']
            await show(output='data',min_good=3,error='min_good requires')
            await show(output='coverage',min_good=0,error='min_good requires')
            await show(output='coverage',pens=pens*6,error='768 cells')
            output=await show(output='svg')
            svg=output['svg']
            assert ET.fromstring(svg).tag.endswith('svg') and 'buckets' not in output['pens'][0]
            assert 'Нет пригодных данных' in svg and '#FEE6E5' in svg and '#EFF2F6' in svg
            hostile=await show(output='svg',pens=[dict(pens[0],label='<script>')])
            assert '<script>' not in hostile['svg'] and '&lt;script&gt;' in hostile['svg']
            await show(archive_sha256='bad',error='archive changed')
            await show(pens=[pens[0]]*2,error='unique archive')
            await show(bins=97,error='288 cells')
            for kind in ('day','month'):
                out=await show(period=dict(kind=kind,date='2025-01-01',offset_minutes=0),bins=31)
                assert out['pens'][0]['maximum']['value']==1000 and len(out['edges'])==32
            return svg

with tempfile.TemporaryDirectory() as tmp:asyncio.run(run(Path(tmp).resolve()))
print('PASS trend extrema, local boundaries, shutdown, skipped, duplicate and escaped SVG via stdio')
