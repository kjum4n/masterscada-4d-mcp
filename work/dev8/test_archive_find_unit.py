"""Catalog search via a synthetic local stdio installation."""
import asyncio,sqlite3,shutil,tempfile,client
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

async def run(tmp):
    target=tmp/'outputs'
    target.mkdir()
    for f in client.entry.parent.glob('*.py'):shutil.copyfile(f,target/f.name)
    folder=tmp/'work/dev8/lab/archives'
    folder.mkdir(parents=True)
    (folder.parent/'current.txt').write_text('fixture',encoding='ascii')
    (folder.parent/'jobs').mkdir()
    db=folder/'station.db'
    with closing(sqlite3.connect(db)) as con:
        con.executescript("""create table sys_props(name,value);
        insert into sys_props values('SchemeVersion','6'),('ProjectID2','test');
        create table data_raw(archive_itemid,layer,source_time,value,status_code);
        create table skipped_data_regions(archive_itemid,layer,t_start,t_end);
        create table items(id,itemid,name,first_time,last_time,path);
        insert into items values(1,10,'Насос А',null,null,'Расход'),(2,20,'Насос Б',null,null,'Расход'),
           (3,10,'Вход 100%',null,null,'Давление'),(4,40,'Уровень',null,null,null),
           (5,10,'Резерв',null,null,'Давление'),(6,60,'Прямой',0,0,'');""")
        con.commit()
    with patch.object(client,'entry',target/client.entry.name):
        async with client.connect(profile='archives') as (_,call):
            async def find(**kw):return await call('archive_find',archive='station',**kw)
            initial=await find(text='рАсХоД',owner_ids=[20,10],kind='field',limit=1)
            assert initial['matched']==initial['matched_owners']==2 and initial['items'][0]['archive_id']==1
            pin=dict(text='рАсХоД',owner_ids=[10,20],kind='field',limit=1,cursor=initial['next_cursor'],archive_sha256=initial['archive_sha256'])
            last=await find(**pin)
            assert last['offset']==1 and last['next_cursor'] is None and last['items'][0]['parameter']==20
            assert (await find(text='вход'))['items'][0]['address_matches']==2
            assert (await find(text='%'))['matched']==1
            assert (await find(kind='direct'))['matched']==2
            assert (await find(field_path='расход'))['matched']==0
            assert (await find(field_path='Расход',owner_ids=[10]))['matched']==1
            await find(**dict(pin,limit=2),error='does not match')
            await find(**dict(pin,owner_ids=[20]),error='does not match')
            await find(**dict(pin,archive_sha256=None),error='repeat the archive hash')
            await find(owner_ids=[1,1],error='distinct owner')
            await find(kind='direct',field_path='Расход',error='exact field')
            with closing(sqlite3.connect(db)) as con:
                con.execute("insert into items values(7,70,'Температура',0,0,'T')")
                con.commit()
            await find(**pin,error='archive changed')
            with closing(sqlite3.connect(db)) as con:
                con.execute("alter table items drop column path")
                con.commit()
            legacy=await find(text='НАСОС')
            assert not legacy['paths_available'] and legacy['matched']==2 and legacy['items'][0]['address_matches'] is None
            await find(kind='field',error='lacks field paths')
with tempfile.TemporaryDirectory() as tmp:asyncio.run(run(Path(tmp).resolve()))
print('PASS local catalog lookup, Unicode, owner selection, legacy path, ambiguity and cursor pins via stdio')
