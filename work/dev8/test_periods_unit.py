"""Deterministic layer-0 fixtures, no access to any editor installation."""
import asyncio,sqlite3,sys,tempfile,json
from datetime import datetime,timedelta
from pathlib import Path
from contextlib import closing
from client import connect
from smoke import verify_tools
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import periods as p

def reject(fn):
    try:fn()
    except (p.ToolError,ValueError):return
    raise AssertionError('Invalid report operation accepted')

def form(kind='shift',day='2024-02-29',metric='counter',**opts):
    setup={'start':'20:00','hours':12} if kind=='shift' else {}
    setup.update(opts)
    return p.Layout(name='ShiftTest',title='Контроль',metric=metric,
        period=p.Period(kind=kind,date=day,offset_minutes=600,**setup))

test=form()
start,end=p.bounds(test.period)
assert (end-start).total_seconds()==43200 and end.isoformat()=='2024-03-01T08:00:00+10:00'
assert p.ticks(datetime.fromisoformat('1970-01-01T00:00:00+00:00'))==116444736000000000
assert p.bounds(form('month','2024-12-01').period)[1].year==2025
for bad in [form('month'),form('day',hours=1),form('day','2023-02-29'),form('shift','1960-01-01')]:
    reject(lambda:p.layout(bad))
for title in ['{Sum(x)}','=1+1','<a>','bad\n']:
    reject(lambda:p.layout(test.model_copy(update={'title':title})))
reject(lambda:p.layout(form(hours=25)))
reject(lambda:p.layout(form(start='25:00')))
reject(lambda:p.archive_file('../other'))
assert p.summary([(1,5),(2,3)])['counter'] is None
assert p.summary([(1,2),(2,None),(3,4)])['counter'] is None
assert p.summary([(1,2),(2,4)],1)['counter'] is None
assert p.summary([])['sum'] is None
assert p.summary([(1,0)])['sum']==0

old=p.store.lab
with tempfile.TemporaryDirectory() as directory:
    p.store.lab=Path(directory).resolve()
    archive=p.store.lab/'archives'
    archive.mkdir()
    db=archive/'replay.db'
    with closing(sqlite3.connect(db)) as con:
        con.executescript("""
        CREATE TABLE sys_props(name text,value text);
        INSERT INTO sys_props VALUES('SchemeVersion','6'),('ProjectID2','test');
        CREATE TABLE items(id integer, itemid integer,name text,type integer,first_time integer,last_time integer);
        INSERT INTO items VALUES(1,23,'Signal',10,null,null);
        CREATE TABLE data_raw(archive_itemid integer,layer integer,source_time integer,value real,status_code integer);
        CREATE TABLE skipped_data_regions(archive_itemid integer,layer integer,t_start integer,t_end integer);
        """)
        def add(hour,value,status=0,layer=0):
            con.execute("insert into data_raw values(1,?,?,?,?)",(layer,p.ticks(start+timedelta(hours=hour)),value,status))
        add(-1,200)
        for i in range(12):add(i,2*i)
        add(12,500)
        add(0,600,layer=1)
        add(0,700,layer=2)
        con.commit()
    try:
        assert p.items('replay',0,10)['items'][0]['parameter']==23
        result=p.query('replay',1,test,2,3)
        assert result['more'] and [r['value'] for r in result['records']]==[4,6,8]
        total=result['total']
        assert result['result']==22 and total['sum']==132 and total['mean']==11 and total['valid']==12
        day=p.query('replay',1,form('day',metric='sum'))
        assert day['result']==212 and len(day['buckets'])==24
        month=p.query('replay',1,form('month','2024-02-01',metric='mean'))
        assert len(month['buckets'])==29 and month['result']==42.4 and month['buckets'][0]['sum'] is None
        empty=p.query('replay',1,form('day','2024-02-28'))
        assert empty['result'] is None and 'no_valid_values' in empty['warnings']
        reject(lambda:p.export('replay',1,test,'0'*64,'both'))
        with closing(sqlite3.connect(db)) as con:
            add(2.5,400,1)
            con.execute('insert into skipped_data_regions values(1,0,?,?)',(p.ticks(start),p.ticks(start)+1))
            con.commit()
        bad=p.query('replay',1,test)
        assert bad['result'] is None and bad['total']['rejected']==1 and bad['total']['gaps']==1
        with closing(sqlite3.connect(db)) as con:
            add(0,400)
            con.commit()
        reject(lambda:p.query('replay',1,test))
        (archive/'replay.db-wal').touch()
        reject(lambda:p.archive_file('replay'))
    finally:p.store.lab=old

async def main():
    async with connect() as (s,c):
        verify_tools((await s.list_tools()).tools)
        await c('archive_items',archive='../x',error='archive key')
        await c('native_period_test',expected_revision='sample',batch=dict(report=2,column=4,forms=[test.model_dump()]),error='Runtime disabled')
        await c('native_report_catalog',expected_revision='sample',limit=0,error='pagination')
asyncio.run(main())
print('PASS: UTC and overnight limits, leap dates, status, gaps, layer filtering, counters, MCP')
